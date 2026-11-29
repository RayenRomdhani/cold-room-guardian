"""
Cold-room fault detection (Step 4), v2 - works on any CSV in the common format.

Usage
-----
  python cold_room_detection.py                      # no arguments: demo
  python cold_room_detection.py --demo               # same, explicit
  python cold_room_detection.py --selftest           # regression tests on synthetic data

  python cold_room_detection.py --normal n1.csv n2.csv \
      --fault fouled_condenser=fouled.csv@12 --fault power_cut=cut.csv@12 \
      [--holdout n3.csv ...] [--out results] [--duty-rel 0.15] [--set k_event=5 ...]

  name=path@start : name is fouled_condenser, refrigerant_leak, door_open or power_cut
                    (other names are allowed: every alarm is then reported);
                    start = fault onset in HOURS from the first row. If omitted, a
                    fault/label column in the CSV is used, otherwise delays are measured
                    from the first row.

Learn "normal" from CSVs of the SAME source (same room, sensors, season) as the fault CSVs.

What is new compared with v1
----------------------------
 1. Faults still active when the file ends (power cut, door left open) are detected.
 2. Isolation Forest uses only the features that exist (works without T_cond), scaled,
    trained on cleaned normal cycles, threshold from held-out normal scores, 3-cycle streak.
 3. Direct sensors are used when present (door contact, compressor current);
    cycle statistics are the fallback. T_evap is an extra Isolation Forest feature.
 4. Robust statistics (median / 1.4826*MAD) for the normal profile.
 5. Sampling-aware: sorts, de-duplicates, splits at logging gaps, debounce scales with dt,
    pull-down = slope of a straight-line fit, explicit handling of numeric time with NaN.
 6. Optional ambient compensation (T_cond - T_amb, duty corrected for ambient).
 7. Alarms are merged into episodes (cool-down), so false alarms are counted per episode.
 8. duty_rel is calibrated on held-out NORMAL data (not on the fault files);
    the sensitivity sweep reports detection delay AND held-out false alarms for every rule.
 9. All thresholds live in one Config (override with --set name=value).
10. Unknown CLI arguments are reported; figure is closed after saving.
"""
import argparse, os, sys, warnings
from dataclasses import dataclass, fields, replace
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

KNOWN_FAULTS = ["fouled_condenser", "refrigerant_leak", "door_open", "power_cut"]


@dataclass
class Config:
    window_h: float = 6.0          # averaging window of the drift rules
    min_cycles: int = 3            # minimum cycles in a window
    duty_rel: float = 0.15         # fouled condenser: duty > normal * (1 + duty_rel)
    tcond_fault_C: float = 5.0     # fouled condenser: T_cond above normal by more than this
    tcond_ok_C: float = 2.0        # leak: T_cond within this of normal
    k_leak: float = 3.0            # leak: sigmas for duty up / pull-down down
    k_event: float = 4.0           # door / power cut: sigmas on ON / OFF duration
    door_pull_ratio: float = 0.6   # door: pull-down below this fraction of normal
    door_on_ratio: float = 1.8     # door: ON run also longer than this multiple of the normal ON time
    door_min_s: float = 300.0      # door contact open longer than this (direct sensor)
    cut_margin_C: float = 0.5      # direct power cut: T_room above normal maximum + margin
    min_run_s: float = 0.0         # debounce; 0 = auto: max(60 s, 3 * sampling step)
    gap_factor: float = 5.0        # a step larger than gap_factor * dt is a logging gap
    if_streak: int = 3             # Isolation Forest: consecutive anomalous cycles
    if_quantile: float = 0.005     # Isolation Forest: score quantile used as threshold
    cooldown_h: float = 6.0        # events closer than this belong to the same alarm episode
    drop_first_cycle: bool = True  # drop the start-up cycle of each normal file


# ---- column names accepted in the common format (case-insensitive). EDIT HERE if needed ----
ALIASES = {
    "T_room":        ["T_room", "T", "T_air", "T_int", "temp_room", "temperature", "T_chamber"],
    "T_cond":        ["T_cond", "T_condenser", "Tcond"],
    "T_evap":        ["T_evap", "T_evaporator", "Tevap"],
    "T_amb":         ["T_amb", "T_ambient", "Tamb", "T_ext", "T_outdoor", "ambient"],
    "compressor_on": ["compressor_on", "s", "comp_on", "compressor", "compressor_state", "state", "on"],
    "current_A":     ["current_A", "current", "I", "I_A", "I_comp", "compressor_current"],
    "door":          ["door_open", "door", "door_contact", "door_state"],
    "fault":         ["fault", "fault_active", "label", "anomaly", "is_fault"],
}
TIME_ALIASES = [("t_s", 1), ("time_s", 1), ("seconds", 1), ("t_min", 60), ("time_min", 60),
                ("t_h", 3600), ("time_h", 3600), ("time", 1), ("t", 1), ("timestamp", None), ("datetime", None)]

PROFILE_FEATS = ["t_on_min", "t_off_min", "duty_c", "pulldown_C_min", "T_cond_eff", "T_evap_on"]
IF_FEATS = PROFILE_FEATS
CYCLE_COLS = ["start_s", "off_start_s", "end_s", "t_on_min", "t_off_min", "duty", "pulldown_C_min",
              "T_cond_on", "T_evap_on", "T_amb_on"]
FLOOR_REL = {"t_on_min": 0.02, "t_off_min": 0.02, "pulldown_C_min": 0.02}   # sigma >= 2 % of the median
FLOOR_ABS = {"duty_c": 0.01, "T_cond_eff": 0.5, "T_evap_on": 0.5}            # ... or an absolute floor


# =============== loading / normalisation ===============
def _find(df, names, exclude=()):
    low = {c.strip().lower(): c for c in df.columns if c not in exclude}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    return None


def _to_time(raw):
    for name, factor in TIME_ALIASES:
        col = _find(raw, [name])
        if col is None:
            continue
        num = pd.to_numeric(raw[col], errors="coerce")
        if num.notna().mean() > 0.9:                     # numeric time (a few NaN rows are allowed)
            return num * (factor or 1), col
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            dt = pd.to_datetime(raw[col], errors="coerce")
        if dt.notna().mean() > 0.9:
            return (dt - dt.dropna().iloc[0]).dt.total_seconds(), col
    raise ValueError(f"no time column (looked for {[n for n, _ in TIME_ALIASES]})")


def _parse_state(series):
    txt = series.astype(str).str.strip().str.lower()
    m = txt.map({"true": 1, "false": 0, "on": 1, "off": 0, "yes": 1, "no": 0})
    return m.fillna(pd.to_numeric(series, errors="coerce"))


def _debounce(s, t, min_s):
    """Merge interior ON/OFF runs shorter than min_s into the previous state (removes glitches)."""
    s = s.astype(int).copy()
    for _ in range(5):
        edges = np.r_[0, np.flatnonzero(np.diff(s)) + 1, len(s)]
        changed = False
        for i in range(1, len(edges) - 2):
            a, b = edges[i], edges[i + 1]
            if t[b] - t[a] < min_s:
                s[a:b] = s[a - 1]
                changed = True
        if not changed:
            break
    return s


def load_csv(path, cfg):
    """DataFrame: t, T_room, T_cond, T_evap, T_amb, current_A, compressor_on, door, fault, seg."""
    raw = pd.read_csv(path)
    try:
        t, tcol = _to_time(raw)
    except ValueError as e:
        raise ValueError(f"{path}: {e}")
    used = {tcol}

    def pick(role):
        col = _find(raw, ALIASES[role], used)
        if col is not None:
            used.add(col)
        return col

    def num(role):
        col = pick(role)
        return pd.to_numeric(raw[col], errors="coerce") if col else pd.Series(np.nan, index=raw.index)

    if _find(raw, ALIASES["T_room"], used) is None:
        raise ValueError(f"{path}: no room temperature column (looked for {ALIASES['T_room']})")
    d = pd.DataFrame({"t": t.to_numpy(float), "T_room": num("T_room"), "T_cond": num("T_cond"),
                      "T_evap": num("T_evap"), "T_amb": num("T_amb")})
    ccol = pick("compressor_on")
    icol = pick("current_A")
    I = pd.to_numeric(raw[icol], errors="coerce") if icol else pd.Series(np.nan, index=raw.index)
    d["current_A"] = I
    if ccol is not None:
        d["compressor_on"] = (_parse_state(raw[ccol]).ffill().fillna(0) > 0.5).astype(int)
    elif icol is not None:
        d["compressor_on"] = (I.fillna(0) > 0.5 * np.nanpercentile(I, 95)).astype(int)
        warnings.warn(f"{path}: compressor state derived from current (> 50 % of the 95th percentile)")
    else:
        raise ValueError(f"{path}: need a compressor state column or a current column")
    dcol = pick("door")
    d["door"] = (_parse_state(raw[dcol]).fillna(0) > 0.5).astype(float) if dcol else np.nan
    fcol = pick("fault")
    if fcol is not None:
        f = raw[fcol].astype(str).str.lower().str.strip()
        d["fault"] = ~f.isin(["0", "0.0", "", "nan", "normal", "none", "false", "ok"])
    else:
        d["fault"] = False

    d = d[d.t.notna() & d.T_room.notna()].sort_values("t").drop_duplicates("t").reset_index(drop=True)
    if len(d) < 10:
        raise ValueError(f"{path}: fewer than 10 usable rows")
    d["t"] = d.t - d.t.iloc[0]
    dt = float(np.median(np.diff(d.t)))
    d["compressor_on"] = _debounce(d.compressor_on.to_numpy(), d.t.to_numpy(),
                                   cfg.min_run_s or max(60.0, 3 * dt))
    d["seg"] = np.r_[0, np.cumsum(np.diff(d.t) > cfg.gap_factor * dt)]       # split at logging gaps
    if d.seg.iloc[-1] > 0:
        print(f"  note: {os.path.basename(path)} has {d.seg.iloc[-1]} logging gap(s); cycles never span a gap")
    d.attrs["dt"] = dt
    return d


# =============== cycles and features ===============
def _slope_down(t, T, a, b):
    """Cooling rate (degC/min, positive = cooling) from a straight-line fit over samples a..b-1."""
    if b - a < 3:
        return np.nan
    return -np.polyfit((t[a:b] - t[a]) / 60.0, T[a:b], 1)[0]


def cycle_features(df):
    """One row per complete cycle: an ON run followed by a finished OFF run, inside one segment."""
    rows = []
    for _, g in df.groupby("seg"):
        t, T, s = g.t.to_numpy(), g.T_room.to_numpy(), g.compressor_on.to_numpy()
        Tc, Te, Ta = g.T_cond.to_numpy(), g.T_evap.to_numpy(), g.T_amb.to_numpy()
        edges = np.r_[0, np.flatnonzero(np.diff(s)) + 1, len(s)]
        for i in range(len(edges) - 2):
            a, b, c = edges[i], edges[i + 1], edges[i + 2]
            if s[a] != 1 or a == 0 or c == len(s):       # skip truncated first run / unfinished OFF run
                continue
            t_on, t_off = t[b] - t[a], t[c] - t[b]
            if t_on <= 0 or t_off <= 0:
                continue
            rows.append(dict(
                start_s=t[a], off_start_s=t[b], end_s=t[c],
                t_on_min=t_on / 60, t_off_min=t_off / 60, duty=t_on / (t_on + t_off),
                pulldown_C_min=_slope_down(t, T, a, b),
                T_cond_on=pd.Series(Tc[a:b]).mean(), T_evap_on=pd.Series(Te[a:b]).mean(),
                T_amb_on=pd.Series(Ta[a:c]).mean()))
    return pd.DataFrame(rows, columns=CYCLE_COLS)


def derive(c, use_amb, slope, amb_mean):
    """Add T_cond_eff (T_cond - T_amb if ambient is used) and duty_c (duty corrected for ambient)."""
    c = c.copy()
    if use_amb:
        if len(c) and c.T_amb_on.isna().all():
            warnings.warn("normal data has an ambient column but this file does not: results unreliable")
        c["T_cond_eff"] = c.T_cond_on - c.T_amb_on
        c["duty_c"] = c.duty - slope * (c.T_amb_on - amb_mean)
    else:
        c["T_cond_eff"] = c.T_cond_on
        c["duty_c"] = c.duty
    return c


# =============== normal profile (robust) ===============
def _stats(df, cols):
    rows = {}
    for f in cols:
        x = df[f].dropna()
        if len(x) == 0:
            rows[f] = dict(median=np.nan, mad_sd=np.nan, std=np.nan, sd_used=np.nan)
            continue
        med = float(x.median())
        mad_sd = 1.4826 * float(np.median(np.abs(x - med)))
        floor = FLOOR_REL[f] * abs(med) if f in FLOOR_REL else FLOOR_ABS.get(f, 0.0)
        rows[f] = dict(median=med, mad_sd=mad_sd, std=float(x.std()), sd_used=max(mad_sd, floor))
    return pd.DataFrame(rows).T


def event_flags(c, mu, sd, cfg):
    """Per-cycle one-off events: (door left open, power cut)."""
    door = ((c.t_on_min > np.maximum(mu.t_on_min + cfg.k_event * sd.t_on_min, cfg.door_on_ratio * mu.t_on_min)) &
            (c.pulldown_C_min < cfg.door_pull_ratio * mu.pulldown_C_min)).to_numpy()
    cut = (c.t_off_min > mu.t_off_min + cfg.k_event * sd.t_off_min).to_numpy()
    return door, cut


def _disturbed(door, cut):
    ev = door | cut
    return ev | np.r_[False, ev[:-1]]           # the event cycle and the recovery cycle after it


class Profile:
    def __init__(self, stats, use_amb, slope, amb_mean, troom_hi, cur_off, train, n_removed):
        self.stats, self.mu, self.sd = stats, stats["median"], stats["sd_used"]
        self.use_amb, self.slope, self.amb_mean = use_amb, slope, amb_mean
        self.troom_hi, self.cur_off_A, self.train, self.n_removed = troom_hi, cur_off, train, n_removed

    def derive(self, c):
        return derive(c, self.use_amb, self.slope, self.amb_mean)


def learn_profile(tables, cfg):
    """tables: list of (dataframe, cycles) of NORMAL files."""
    parts = [(c.iloc[1:] if cfg.drop_first_cycle else c) for _, c in tables if len(c) > 1]
    train = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=CYCLE_COLS)
    if len(train) < 5:
        raise ValueError("fewer than 5 normal cycles: cannot learn a profile")
    use_amb = bool(train.T_amb_on.notna().all())
    amb_mean = float(train.T_amb_on.mean()) if use_amb else np.nan
    # pass 1: remove one-off disturbances (robust statistics tolerate them), pass 2: final profile
    t1 = derive(train, use_amb, 0.0, amb_mean)
    st1 = _stats(t1, ["t_on_min", "t_off_min", "pulldown_C_min"])
    door, cut = event_flags(t1, st1["median"], st1["sd_used"], cfg)
    dist = _disturbed(door, cut)
    clean = train[~dist].reset_index(drop=True)
    slope = 0.0
    if use_amb and clean.T_amb_on.std() > 0.5 and len(clean) >= 30:
        slope = float(np.polyfit(clean.T_amb_on - amb_mean, clean.duty, 1)[0])
    clean = derive(clean, use_amb, slope, amb_mean)
    stats = _stats(clean, PROFILE_FEATS)
    hi = [df.T_room[df.t >= c.end_s.iloc[0]].to_numpy() for df, c in tables if len(c)]
    troom_hi = float(np.percentile(np.concatenate(hi), 99.9) + cfg.cut_margin_C)
    cur = pd.concat([df.current_A[df.compressor_on == 1] for df, _ in tables])
    cur_off = 0.2 * float(cur.median()) if cur.notna().any() else np.nan
    return Profile(stats, use_amb, slope, amb_mean, troom_hi, cur_off, clean, int(dist.sum()))


# =============== rules ===============
def _roll(c, col, cfg):
    s = pd.Series(c[col].to_numpy(), index=pd.to_timedelta(c.end_s.to_numpy(), unit="s"))
    return s.rolling(pd.Timedelta(hours=cfg.window_h), min_periods=cfg.min_cycles).mean().to_numpy()


def rule_events(c, prof, cfg):
    """Cycle-based rules -> list of (rule, time_s at which the alarm can first be raised)."""
    if len(c) == 0:
        return []
    mu, sd = prof.mu, prof.sd
    door, cut = event_flags(c, mu, sd, cfg)
    dist = _disturbed(door, cut)
    clean = c.copy()
    clean.loc[dist, ["duty_c", "T_cond_eff", "pulldown_C_min"]] = np.nan   # keep one-offs out of the drift rules
    duty6, tc6, pd6 = (_roll(clean, k, cfg) for k in ("duty_c", "T_cond_eff", "pulldown_C_min"))
    has_tc = bool(np.isfinite(mu.T_cond_eff)) and bool(c.T_cond_eff.notna().any())
    tc_high = (tc6 > mu.T_cond_eff + cfg.tcond_fault_C) if has_tc else np.ones(len(c), bool)
    tc_norm = (tc6 < mu.T_cond_eff + cfg.tcond_ok_C) if has_tc else np.ones(len(c), bool)
    fouled = (duty6 > mu.duty_c * (1 + cfg.duty_rel)) & tc_high & ~dist
    leak = ((pd6 < mu.pulldown_C_min - cfg.k_leak * sd.pulldown_C_min) &
            (duty6 > mu.duty_c + cfg.k_leak * sd.duty_c) & tc_norm & ~dist)
    end, st, off = c.end_s.to_numpy(), c.start_s.to_numpy(), c.off_start_s.to_numpy()
    lim_on = max(mu.t_on_min + cfg.k_event * sd.t_on_min, cfg.door_on_ratio * mu.t_on_min) * 60
    lim_off = (mu.t_off_min + cfg.k_event * sd.t_off_min) * 60
    ev = [("fouled_condenser", t) for t in end[fouled]]
    ev += [("refrigerant_leak", t) for t in end[leak]]
    ev += [("door_open", t + lim_on) for t in st[door]]       # raised when the limit elapses
    ev += [("power_cut", t + lim_off) for t in off[cut]]
    return ev


def trailing_events(df, prof, cfg):
    """A run still in progress at the end of the file (it never produces a complete cycle)."""
    g = df[df.seg == df.seg.iloc[-1]]
    if len(g) < 3:
        return []
    t, T, s = g.t.to_numpy(), g.T_room.to_numpy(), g.compressor_on.to_numpy()
    a = np.r_[0, np.flatnonzero(np.diff(s)) + 1][-1]
    mu, sd = prof.mu, prof.sd
    elapsed = (t[-1] - t[a]) / 60
    if s[a] == 0:
        lim = mu.t_off_min + cfg.k_event * sd.t_off_min
        return [("power_cut", t[a] + lim * 60)] if elapsed > lim else []
    lim = max(mu.t_on_min + cfg.k_event * sd.t_on_min, cfg.door_on_ratio * mu.t_on_min)
    pull = _slope_down(t, T, a, len(s))                       # pull-down over the part seen so far
    if elapsed > lim and pull < cfg.door_pull_ratio * mu.pulldown_C_min:
        return [("door_open", t[a] + lim * 60)]
    return []


def direct_events(df, prof, cfg):
    """Direct sensors, when present: door contact, compressor current."""
    ev, t = [], df.t.to_numpy()
    if df.door.notna().any():
        d = df.door.fillna(0).to_numpy() > 0.5
        edges = np.r_[0, np.flatnonzero(np.diff(d.astype(int))) + 1, len(d)]
        for a, b in zip(edges[:-1], edges[1:]):
            if d[a] and t[b - 1] - t[a] >= cfg.door_min_s:
                ev.append(("door_open", t[a] + cfg.door_min_s))
    if np.isfinite(prof.cur_off_A) and df.current_A.notna().any():
        m = (df.current_A.to_numpy() < prof.cur_off_A) & (df.T_room.to_numpy() > prof.troom_hi)
        ev += [("power_cut", x * 60.0) for x in np.unique(np.floor(t[m] / 60))]
    return ev


def all_rule_events(df, c, prof, cfg):
    return rule_events(c, prof, cfg) + direct_events(df, prof, cfg) + trailing_events(df, prof, cfg)


# =============== Isolation Forest ===============
def train_iforest(train, ref, cfg):
    from sklearn.ensemble import IsolationForest
    from sklearn.preprocessing import StandardScaler
    feats = [f for f in IF_FEATS if train[f].notna().any()]
    fill = train[feats].median()
    scaler = StandardScaler().fit(train[feats].fillna(fill))
    iso = IsolationForest(n_estimators=300, contamination="auto", random_state=0)
    iso.fit(scaler.transform(train[feats].fillna(fill)))
    thr = float(np.quantile(iso.decision_function(scaler.transform(ref[feats].fillna(fill))), cfg.if_quantile))
    return dict(feats=feats, fill=fill, scaler=scaler, iso=iso, thr=thr)


def iforest_events(c, m, cfg):
    if len(c) == 0:
        return []
    score = m["iso"].decision_function(m["scaler"].transform(c[m["feats"]].fillna(m["fill"])))
    flag = pd.Series((score < m["thr"]).astype(int))
    streak = (flag.rolling(cfg.if_streak).sum() == cfg.if_streak).to_numpy()
    return [("iforest", t) for t in c.end_s.to_numpy()[streak]]


# =============== alarms -> episodes -> evaluation ===============
def episodes(ev, cooldown_s):
    out = {}
    for r in sorted({r for r, _ in ev}):
        starts, last = [], -np.inf
        for t in np.sort([t for rr, t in ev if rr == r]):
            if t - last > cooldown_s:
                starts.append(float(t))
            last = t
        out[r] = starts
    return out


def n_false(ev, t0, cfg):
    eps = episodes(ev, cfg.cooldown_h * 3600)
    return sum(1 for r in eps for s in eps[r] if s < t0)


def summarise(name, start_h, ev, ev_if, cfg):
    t0 = (start_h or 0.0) * 3600
    after = [(r, t) for r, t in ev if t >= t0]
    if name in KNOWN_FAULTS:
        hits = sorted(t for r, t in after if r == name)
        cross = sorted({r for r, _ in after if r != name})
    else:
        hits, cross = sorted(t for _, t in after), []
    hits_if = sorted(t for _, t in ev_if if t >= t0)
    return dict(fault=name, fault_start_h=start_h,
                rule_detected=bool(hits), rule_delay_h=round((hits[0] - t0) / 3600, 2) if hits else None,
                false_alarms_before=n_false(ev, t0, cfg), other_rules_after=",".join(cross) or "-",
                iforest_detected=bool(hits_if), iforest_delay_h=round((hits_if[0] - t0) / 3600, 2) if hits_if else None,
                iforest_false_before=n_false(ev_if, t0, cfg),
                note="" if start_h is not None else "no onset given: delay measured from first row")


def calibrate_duty_rel(hold, prof, cfg):
    """Smallest duty_rel with no fouled-condenser alarm on held-out NORMAL data."""
    for rel in (0.10, 0.15, 0.20, 0.25, 0.30):
        c2 = replace(cfg, duty_rel=rel)
        n = sum(len(episodes([e for e in all_rule_events(df, c, prof, c2) if e[0] == "fouled_condenser"],
                             cfg.cooldown_h * 3600).get("fouled_condenser", [])) for df, c in hold)
        if n == 0:
            return rel
    warnings.warn("duty_rel: every candidate up to 0.30 gives false alarms on the held-out normal data")
    return 0.30


SWEEP = {"fouled_condenser": ("duty_rel", [0.10, 0.15, 0.20, 0.25]),
         "refrigerant_leak": ("k_leak", [2.0, 3.0, 4.0]),
         "door_open": ("k_event", [3.0, 4.0, 5.0]),
         "power_cut": ("k_event", [3.0, 4.0, 5.0])}


# =============== pipeline ===============
def parse_fault(arg):
    name, rest = arg.split("=", 1)
    path, _, start = rest.partition("@")
    return name, path, (float(start) if start else None)


def run_pipeline(normal_files, fault_specs, holdout_files, out, cfg, auto_duty=False, plot=True):
    os.makedirs(out, exist_ok=True)
    pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)

    nd = [load_csv(f, cfg) for f in normal_files]
    prof = learn_profile([(d, cycle_features(d)) for d in nd], cfg)
    prof.stats.round(4).to_csv(f"{out}/normal_profile.csv")
    print(f"=== Normal profile ({len(prof.train)} cycles from {len(normal_files)} file(s); "
          f"{prof.n_removed} disturbed cycles removed) ===")
    print(prof.stats.round(4))
    print(f"ambient compensation: {'on' if prof.use_amb else 'off'}"
          f"{f' (duty slope {prof.slope:.4f}/degC)' if prof.use_amb else ''}; "
          f"T_room alarm level (direct power-cut rule): {prof.troom_hi:.2f}; "
          f"no-current level: {prof.cur_off_A:.2f} A\n")
    if len(prof.train) < 30:
        print("WARNING: fewer than 30 normal cycles - the profile and the Isolation Forest are unreliable.\n")

    hold = []
    for f in holdout_files:
        d = load_csv(f, cfg)
        hold.append((d, prof.derive(cycle_features(d))))
    if auto_duty and hold:
        cfg = replace(cfg, duty_rel=calibrate_duty_rel(hold, prof, cfg))
        print(f"duty_rel calibrated on held-out normal data: {cfg.duty_rel:.2f}")
    elif auto_duty:
        print(f"duty_rel = {cfg.duty_rel:.2f} (no held-out normal files to calibrate it)")

    ref = pd.concat([c.iloc[1:] for _, c in hold], ignore_index=True) if hold else prof.train
    ref = ref if len(ref) >= 100 else prof.train
    model = train_iforest(prof.train, ref, cfg)
    print(f"Isolation Forest: features {model['feats']}, threshold {model['thr']:.4f} "
          f"(from {'held-out' if ref is not prof.train else 'training'} normal scores)\n")

    holdout = dict(rule_episodes=0, if_episodes=0, cycles=0)
    if hold:
        for d, c in hold:
            ev = all_rule_events(d, c, prof, cfg)
            holdout["rule_episodes"] += sum(len(v) for v in episodes(ev, cfg.cooldown_h * 3600).values())
            holdout["if_episodes"] += sum(len(v) for v in episodes(iforest_events(c, model, cfg),
                                                                   cfg.cooldown_h * 3600).values())
            holdout["cycles"] += len(c)
        print(f"Held-out normal ({len(hold)} file(s), {holdout['cycles']} cycles): "
              f"rule alarm episodes = {holdout['rule_episodes']}, Isolation Forest episodes = {holdout['if_episodes']}\n")

    rows, tables = [], {}
    for name, path, start_h in fault_specs:
        d = load_csv(path, cfg)
        if start_h is None and d.fault.any():
            start_h = float(d.t[d.fault.idxmax()] / 3600)
        c = prof.derive(cycle_features(d))
        tables[name] = (d, c, start_h)
        c.to_csv(f"{out}/cycles_{name}.csv", index=False)
        rows.append(summarise(name, start_h, all_rule_events(d, c, prof, cfg), iforest_events(c, model, cfg), cfg))
    summary = pd.DataFrame(rows).set_index("fault")
    summary.to_csv(f"{out}/detection_summary.csv")
    print("=== Detection summary (delay in hours after fault start; false alarms counted as episodes) ===")
    print(summary)

    print("\nSensitivity (informational - thresholds are NOT tuned on these fault files):")
    for name, (d, c, start_h) in tables.items():
        if name not in SWEEP:
            continue
        param, values = SWEEP[name]
        t0 = (start_h or 0.0) * 3600
        print(f"  {name}: {param}")
        for v in values:
            c2 = replace(cfg, **{param: v})
            hits = sorted(t for r, t in all_rule_events(d, c, prof, c2) if r == name and t >= t0)
            fa = sum(len(episodes([e for e in all_rule_events(hd, hc, prof, c2) if e[0] == name],
                                  cfg.cooldown_h * 3600).get(name, [])) for hd, hc in hold)
            print(f"    {param}={v:<5} -> " + (f"detected after {(hits[0] - t0) / 3600:.2f} h" if hits else "not detected")
                  + (f", held-out false episodes: {fa}" if hold else ""))

    if plot:
        _plot(tables, prof, cfg, out)
    print(f"Results saved in: {os.path.abspath(out)}")
    return dict(summary=summary, holdout=holdout, profile=prof, cfg=cfg)


def _plot(tables, prof, cfg, out):
    try:
        import matplotlib
        import matplotlib.pyplot as plt
        fig, axes = plt.subplots(len(tables), 2, figsize=(12, 2.4 * len(tables)), sharex=True, squeeze=False)
        for ax_row, (name, (d, c, start_h)) in zip(axes, tables.items()):
            h = c.end_s / 3600
            ax_row[0].plot(h, c.duty_c, ".", ms=4); ax_row[0].plot(h, _roll(c, "duty_c", cfg), "-")
            ax_row[0].axhline(prof.mu.duty_c, c="gray", ls="--", lw=0.8)
            ax_row[0].axhline(prof.mu.duty_c * (1 + cfg.duty_rel), c="r", ls="--", lw=0.8)
            ax_row[1].plot(h, c.T_cond_eff, ".", ms=4)
            ax_row[1].axhline(prof.mu.T_cond_eff, c="gray", ls="--", lw=0.8)
            for ax in ax_row:
                if start_h is not None:
                    ax.axvline(start_h, c="red", ls=":")
            ax_row[0].set_ylabel(name.replace("_", " "), fontsize=8)
        axes[0][0].set_title("duty cycle (dots), 6 h mean (line), threshold (red)")
        axes[0][1].set_title("T_cond while ON" + (" - T_amb" if prof.use_amb else "") + " [degC]")
        for ax in axes[-1]:
            ax.set_xlabel("time [h]")
        plt.tight_layout(); plt.savefig(f"{out}/detection_features.png", dpi=130)
        print(f"\nFigure saved: {out}/detection_features.png")
        if matplotlib.get_backend().lower() != "agg":
            plt.show()
        plt.close(fig)
    except Exception as e:
        print("plot skipped:", e)


# =============== built-in simulator (used when cold_room_scenarios is not importable) ===============
def simulate(scenario, hours, seed=0, t_amb=25.0, fault_start_h=12.0, dt=10.0):
    rng = np.random.default_rng(seed)
    n, f0 = int(hours * 3600 / dt), fault_start_h * 3600
    T, Tc, on, since = 8.0, t_amb + 2, 1, 0.0
    rows = []
    for k in range(n):
        ts = k * dt
        amb = t_amb + 1.5 * np.sin(2 * np.pi * ts / 86400)
        active = scenario != "normal" and ts >= f0
        eff = 0.78 if active and scenario in ("fouled_condenser", "refrigerant_leak") else 1.0
        hot = 8.0 if active and scenario == "fouled_condenser" else 0.0
        door = int(active and scenario == "door_open" and ts < f0 + 1200)
        cut = active and scenario == "power_cut" and ts < f0 + 3 * 3600
        if cut:
            on = 0
        elif on == 0 and T > 4.5 and ts - since >= 180:
            on, since = 1, ts
        elif on == 1 and T < 3.5 and ts - since >= 180:
            on, since = 0, ts
        T += (8e-5 * (amb - T) * (4.0 if door else 1.0) - 4e-3 * eff * on) * dt + rng.normal(0, 0.01)
        Tc += ((amb + (12 + hot if on else 2)) - Tc) * dt / 120
        cur = 0.0 if cut else (3.4 if active and scenario == "refrigerant_leak" else 4.0) * on * (1 + 0.02 * rng.normal()) + 0.02
        rows.append(dict(t_s=ts, T_room=T + rng.normal(0, 0.05), T_cond=Tc + rng.normal(0, 0.1),
                         T_evap=(-8.0 if on else T - 1) + rng.normal(0, 0.1), T_amb=amb,
                         compressor_on=on, current_A=cur, door_open=door, fault=int(active)))
    return pd.DataFrame(rows)


def make_demo_inputs(folder):
    try:
        import cold_room_scenarios as sim
        print("Using cold_room_scenarios.simulate")
    except ImportError:
        sim = sys.modules[__name__]
        print("cold_room_scenarios not found: using the built-in simulator")
    os.makedirs(folder, exist_ok=True)
    print(f"Generating demo CSVs in {folder} ...")
    rng = np.random.default_rng(1)
    normal = []
    for i in range(8):
        p = f"{folder}/normal_{i}.csv"
        sim.simulate("normal", 24, seed=100 + i, t_amb=rng.normal(25, 0.5)).to_csv(p, index=False); normal.append(p)
    rng = np.random.default_rng(7)
    hold = []
    for i in range(5):
        p = f"{folder}/holdout_{i}.csv"
        sim.simulate("normal", 48, seed=200 + i, t_amb=rng.normal(25, 0.5)).to_csv(p, index=False); hold.append(p)
    faults = []
    for k, f in enumerate(KNOWN_FAULTS):
        p = f"{folder}/{f}.csv"
        sim.simulate(f, 48, seed=300 + k, fault_start_h=12.0).to_csv(p, index=False); faults.append((f, p, 12.0))
    return normal, faults, hold


# =============== self-test ===============
def selftest(out):
    cfg, ok = Config(), True

    def check(cond, msg):
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + msg)
        ok &= bool(cond)

    normal, faults, hold = make_demo_inputs(f"{out}/input")
    r = run_pipeline(normal, faults, hold, f"{out}/full", cfg, auto_duty=True, plot=False)
    s = r["summary"]
    for f in KNOWN_FAULTS:
        check(s.loc[f, "rule_detected"], f"full columns: {f} detected by rules (delay {s.loc[f, 'rule_delay_h']} h)")
    check(r["holdout"]["rule_episodes"] == 0, "full columns: no rule alarm on held-out normal data")

    # minimal columns: only time, T_room, compressor state -> everything is inferred
    mdir = f"{out}/input_min"; os.makedirs(mdir, exist_ok=True)

    def slim(p, rows=None):
        d = pd.read_csv(p)[["t_s", "T_room", "compressor_on"]]
        q = f"{mdir}/{os.path.basename(p)}"
        (d if rows is None else d.iloc[:rows]).to_csv(q, index=False)
        return q
    n2, h2 = [slim(p) for p in normal], [slim(p) for p in hold]
    f2 = [(n, slim(p), st) for n, p, st in faults]
    r = run_pipeline(n2, f2, h2, f"{out}/minimal", cfg, auto_duty=True, plot=False)
    s = r["summary"]
    for f in KNOWN_FAULTS:
        check(s.loc[f, "rule_detected"], f"minimal columns (no T_cond/door/current): {f} detected")
    check(r["holdout"]["rule_episodes"] == 0, "minimal columns: no rule alarm on held-out normal data")

    # fault still active when the file ends: file stops 30 min after a 3 h power cut / door fault begins
    trunc = [("power_cut", slim(faults[3][1], rows=int(12.5 * 360)), 12.0)]
    r = run_pipeline(n2, trunc, h2, f"{out}/trailing", cfg, plot=False)
    check(r["summary"].loc["power_cut", "rule_detected"], "trailing power cut (file ends during the fault) detected")

    # logging gap must not look like a power cut
    d = pd.read_csv(hold[0]); d = d[(d.t_s < 20 * 3600) | (d.t_s > 22 * 3600)]
    gp = f"{out}/input/gap.csv"; d.to_csv(gp, index=False)
    r = run_pipeline(normal, faults[:1], [gp], f"{out}/gap", cfg, plot=False)
    check(r["holdout"]["rule_episodes"] == 0, "2 h logging gap in normal data raises no alarm")
    print("\nSELFTEST " + ("PASSED" if ok else "FAILED"))
    return ok


# =============== command line ===============
def _apply_overrides(cfg, items):
    types = {f.name: f.type for f in fields(Config)}
    for it in items:
        k, _, v = it.partition("=")
        if k not in types:
            raise SystemExit(f"--set: unknown parameter '{k}'. Valid: {', '.join(types)}")
        cfg = replace(cfg, **{k: (v.lower() in ("1", "true", "yes")) if types[k] in (bool, "bool") else
                              (int if types[k] in (int, "int") else float)(v)})
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--normal", nargs="+", help="normal CSV(s) used to learn the normal profile")
    ap.add_argument("--fault", action="append", default=[], help="name=path[@start_hours] (repeatable)")
    ap.add_argument("--holdout", nargs="*", default=[], help="extra normal CSVs: false alarms, duty_rel and IF threshold")
    ap.add_argument("--out", default="data/step4")
    ap.add_argument("--duty-rel", type=float, default=None,
                    help="fouled-condenser duty rise; default: calibrated on --holdout if given, else 0.15")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="override any Config parameter")
    ap.add_argument("--demo", action="store_true", help="generate demo CSVs and run on them")
    ap.add_argument("--selftest", action="store_true", help="run regression tests on synthetic data")
    a, unknown = ap.parse_known_args(argv)
    if unknown:
        msg = f"unrecognised arguments: {unknown}"
        if "ipykernel" in sys.modules:
            print("WARNING:", msg)
        else:
            ap.error(msg)
    cfg = _apply_overrides(Config(), a.set)
    auto = a.duty_rel is None and not any(s.startswith("duty_rel=") for s in a.set)
    if a.duty_rel is not None:
        cfg = replace(cfg, duty_rel=a.duty_rel)
    if a.selftest:
        sys.exit(0 if selftest(a.out) else 1)
    if a.normal and a.fault:
        run_pipeline(a.normal, [parse_fault(f) for f in a.fault], a.holdout, a.out, cfg, auto)
    elif a.normal or a.fault:
        ap.error("--normal and --fault must be given together (or use --demo)")
    else:
        if not a.demo:
            print("No input files given: running the demo (use --help to see how to pass your own CSVs).\n")
        normal, faults, hold = make_demo_inputs(f"{a.out}/input")
        run_pipeline(normal, faults, hold, a.out, cfg, auto)


if __name__ == "__main__":
    main()