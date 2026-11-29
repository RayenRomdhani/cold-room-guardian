"""Cold-room fault detection: robust normal profile, rules and Isolation Forest (ported from step 4).

Learn "normal" from recordings of the SAME source (same room, sensors, season) as the fault
recordings. Every input may be a CSV path or an already-read frame in the common format.

Highlights of the method: faults still active when the file ends are detected; the Isolation
Forest uses only the features that exist and a threshold from held-out normal scores; direct
sensors (door contact, compressor current) are used when present; the profile uses robust
statistics (median, 1.4826 * MAD); sampling-aware loading (sort, de-duplicate, split at logging
gaps, debounce scaled with dt); optional ambient compensation; alarms are merged into episodes
so false alarms are counted per episode; ``duty_rel`` is calibrated on held-out NORMAL data.
"""
from __future__ import annotations

import logging
import warnings
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from coldroom.config import DetectionConfig
from coldroom.features import CYCLE_COLS, cycle_features, derive, slope_down
from coldroom.io import DETECTION_ROLES, normalise

log = logging.getLogger(__name__)

Source = str | Path | pd.DataFrame
Event = tuple[str, float]

KNOWN_FAULTS = ["fouled_condenser", "refrigerant_leak", "door_open", "power_cut"]
PROFILE_FEATS = ["t_on_min", "t_off_min", "duty_c", "pulldown_C_min", "T_cond_eff", "T_evap_on"]
IF_FEATS = PROFILE_FEATS
FLOOR_REL = {"t_on_min": 0.02, "t_off_min": 0.02, "pulldown_C_min": 0.02}   # sigma >= 2 % of the median
FLOOR_ABS = {"duty_c": 0.01, "T_cond_eff": 0.5, "T_evap_on": 0.5}            # ... or an absolute floor
DUTY_REL_CANDIDATES = (0.10, 0.15, 0.20, 0.25, 0.30)
SWEEP = {"fouled_condenser": ("duty_rel", [0.10, 0.15, 0.20, 0.25]),
         "refrigerant_leak": ("k_leak", [2.0, 3.0, 4.0]),
         "door_open": ("k_event", [3.0, 4.0, 5.0]),
         "power_cut": ("k_event", [3.0, 4.0, 5.0])}


# =============== loading ===============
def load(src: Source, cfg: DetectionConfig) -> pd.DataFrame:
    """Normalised frame (t, T_room, T_cond, T_evap, T_amb, current_A, compressor_on, door, fault, seg).

    Args:
        src: CSV path or raw frame in the common format.
        cfg: detection settings (``min_run_s``, ``gap_factor``).

    Raises:
        ValueError: the data cannot be used (message names the file when ``src`` is a path).
    """
    try:
        raw = src if isinstance(src, pd.DataFrame) else pd.read_csv(src)
        d = normalise(raw, DETECTION_ROLES, min_rows=10, min_run_s=cfg.min_run_s,
                      gap_factor=cfg.gap_factor)
    except ValueError as e:
        raise ValueError(f"{src if not isinstance(src, pd.DataFrame) else 'frame'}: {e}") from e
    dt = d.attrs["dt"]
    d = d[["t", "T_room", "T_cond", "T_evap", "T_amb", "current_A", "compressor_on", "door", "fault", "seg"]]
    d.attrs["dt"] = dt
    return d


# =============== normal profile (robust) ===============
def _stats(df: pd.DataFrame, cols: Sequence[str]) -> pd.DataFrame:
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


def event_flags(c: pd.DataFrame, mu: pd.Series, sd: pd.Series, cfg: DetectionConfig) -> tuple[np.ndarray, np.ndarray]:
    """Per-cycle one-off events: (door left open, power cut)."""
    door = ((c.t_on_min > np.maximum(mu.t_on_min + cfg.k_event * sd.t_on_min, cfg.door_on_ratio * mu.t_on_min)) &
            (c.pulldown_C_min < cfg.door_pull_ratio * mu.pulldown_C_min)).to_numpy()
    cut = (c.t_off_min > mu.t_off_min + cfg.k_event * sd.t_off_min).to_numpy()
    return door, cut


def _disturbed(door: np.ndarray, cut: np.ndarray) -> np.ndarray:
    ev = door | cut
    return ev | np.r_[False, ev[:-1]]           # the event cycle and the recovery cycle after it


class Profile:
    """Learned normal behaviour: robust statistics plus ambient compensation and direct-sensor levels."""

    def __init__(self, stats: pd.DataFrame, use_amb: bool, slope: float, amb_mean: float, troom_hi: float,
                 cur_off: float, train: pd.DataFrame, n_removed: int) -> None:
        self.stats, self.mu, self.sd = stats, stats["median"], stats["sd_used"]
        self.use_amb, self.slope, self.amb_mean = use_amb, slope, amb_mean
        self.troom_hi, self.cur_off_A, self.train, self.n_removed = troom_hi, cur_off, train, n_removed

    def derive(self, c: pd.DataFrame) -> pd.DataFrame:
        """Add the ambient-corrected columns to a cycle table."""
        return derive(c, self.use_amb, self.slope, self.amb_mean)


def learn_profile(tables: Sequence[tuple[pd.DataFrame, pd.DataFrame]], cfg: DetectionConfig) -> Profile:
    """Learn the normal profile from a list of (normalised frame, cycle table) of NORMAL files."""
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
def _roll(c: pd.DataFrame, col: str, cfg: DetectionConfig) -> np.ndarray:
    s = pd.Series(c[col].to_numpy(), index=pd.to_timedelta(c.end_s.to_numpy(), unit="s"))
    return s.rolling(pd.Timedelta(hours=cfg.window_h), min_periods=cfg.min_cycles).mean().to_numpy()


def rule_events(c: pd.DataFrame, prof: Profile, cfg: DetectionConfig) -> list[Event]:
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


def trailing_events(df: pd.DataFrame, prof: Profile, cfg: DetectionConfig) -> list[Event]:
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
    pull = slope_down(t, T, a, len(s))                        # pull-down over the part seen so far
    if elapsed > lim and pull < cfg.door_pull_ratio * mu.pulldown_C_min:
        return [("door_open", t[a] + lim * 60)]
    return []


def direct_events(df: pd.DataFrame, prof: Profile, cfg: DetectionConfig) -> list[Event]:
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


def all_rule_events(df: pd.DataFrame, c: pd.DataFrame, prof: Profile, cfg: DetectionConfig) -> list[Event]:
    """Cycle rules, direct-sensor rules and trailing-run rules together."""
    return rule_events(c, prof, cfg) + direct_events(df, prof, cfg) + trailing_events(df, prof, cfg)


# =============== Isolation Forest ===============
def train_iforest(train: pd.DataFrame, ref: pd.DataFrame, cfg: DetectionConfig) -> dict:
    """Isolation Forest on the available features; threshold = ``if_quantile`` of the ``ref`` scores."""
    from sklearn.ensemble import IsolationForest
    from sklearn.preprocessing import StandardScaler
    feats = [f for f in IF_FEATS if train[f].notna().any()]
    fill = train[feats].median()
    scaler = StandardScaler().fit(train[feats].fillna(fill))
    iso = IsolationForest(n_estimators=300, contamination="auto", random_state=0)
    iso.fit(scaler.transform(train[feats].fillna(fill)))
    thr = float(np.quantile(iso.decision_function(scaler.transform(ref[feats].fillna(fill))), cfg.if_quantile))
    return dict(feats=feats, fill=fill, scaler=scaler, iso=iso, thr=thr)


def iforest_events(c: pd.DataFrame, m: dict, cfg: DetectionConfig) -> list[Event]:
    """Alarms where ``if_streak`` consecutive cycles score below the threshold."""
    if len(c) == 0:
        return []
    score = m["iso"].decision_function(m["scaler"].transform(c[m["feats"]].fillna(m["fill"])))
    flag = pd.Series((score < m["thr"]).astype(int))
    streak = (flag.rolling(cfg.if_streak).sum() == cfg.if_streak).to_numpy()
    return [("iforest", t) for t in c.end_s.to_numpy()[streak]]


# =============== alarms -> episodes -> evaluation ===============
def episodes(ev: Sequence[Event], cooldown_s: float) -> dict[str, list[float]]:
    """Merge alarms of each rule closer than ``cooldown_s`` into episodes (start times)."""
    out = {}
    for r in sorted({r for r, _ in ev}):
        starts, last = [], -np.inf
        for t in np.sort([t for rr, t in ev if rr == r]):
            if t - last > cooldown_s:
                starts.append(float(t))
            last = t
        out[r] = starts
    return out


def n_false(ev: Sequence[Event], t0: float, cfg: DetectionConfig) -> int:
    """Alarm episodes that start before the fault onset ``t0`` (seconds)."""
    eps = episodes(ev, cfg.cooldown_h * 3600)
    return sum(1 for r in eps for s in eps[r] if s < t0)


def summarise(name: str, start_h: float | None, ev: Sequence[Event], ev_if: Sequence[Event],
              cfg: DetectionConfig) -> dict:
    """One summary row: detection and delay of rules and Isolation Forest, false alarms before onset."""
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
                iforest_detected=bool(hits_if),
                iforest_delay_h=round((hits_if[0] - t0) / 3600, 2) if hits_if else None,
                iforest_false_before=n_false(ev_if, t0, cfg),
                note="" if start_h is not None else "no onset given: delay measured from first row")


def calibrate_duty_rel(hold: Sequence[tuple[pd.DataFrame, pd.DataFrame]], prof: Profile,
                       cfg: DetectionConfig) -> float:
    """Smallest duty_rel with no fouled-condenser alarm on held-out NORMAL data."""
    for rel in DUTY_REL_CANDIDATES:
        c2 = replace(cfg, duty_rel=rel)
        n = sum(len(episodes([e for e in all_rule_events(df, c, prof, c2) if e[0] == "fouled_condenser"],
                             cfg.cooldown_h * 3600).get("fouled_condenser", [])) for df, c in hold)
        if n == 0:
            return rel
    warnings.warn(f"duty_rel: every candidate up to {DUTY_REL_CANDIDATES[-1]} gives false alarms "
                  "on the held-out normal data")
    return DUTY_REL_CANDIDATES[-1]


# =============== pipeline ===============
def run_pipeline(normal: Sequence[Source], faults: Sequence[tuple[str, Source, float | None]],
                 holdout: Sequence[Source], cfg: DetectionConfig, auto_duty: bool = False,
                 out: Path | None = None, plot: bool = False) -> dict:
    """Learn the normal profile, run the rules and the Isolation Forest on every fault recording.

    Args:
        normal: NORMAL recordings (paths or frames) the profile is learned from.
        faults: ``(name, recording, onset_h)``; ``onset_h`` None uses a fault/label column if any,
            else delays are measured from the first row.
        holdout: extra NORMAL recordings for false alarms, ``duty_rel`` and the forest threshold.
        cfg: thresholds.
        auto_duty: calibrate ``duty_rel`` on the held-out data.
        out: folder for ``normal_profile.csv``, ``cycles_<fault>.csv``, ``detection_summary.csv``
            (and the figure); nothing is written when None.
        plot: save ``detection_features.png`` (needs ``out``).

    Returns:
        ``summary`` (frame indexed by fault), ``holdout`` (counts), ``profile``, ``cfg`` (with the
        calibrated ``duty_rel``) and ``events`` (fault -> list of ``(rule, t_s)``).
    """
    if plot and out is None:
        raise ValueError("plot=True needs an output folder")
    if out is not None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)

    nd = [load(f, cfg) for f in normal]
    prof = learn_profile([(d, cycle_features(d)) for d in nd], cfg)
    log.info("normal profile: %d cycles from %d file(s), %d disturbed cycles removed\n%s",
             len(prof.train), len(nd), prof.n_removed, prof.stats.round(4))
    log.info("ambient compensation: %s; T_room alarm level %.2f; no-current level %.2f A",
             f"on (duty slope {prof.slope:.4f}/degC)" if prof.use_amb else "off", prof.troom_hi, prof.cur_off_A)
    if len(prof.train) < 30:
        log.warning("fewer than 30 normal cycles - the profile and the Isolation Forest are unreliable")
    if out is not None:
        prof.stats.round(4).to_csv(out / "normal_profile.csv")

    hold = []
    for f in holdout:
        d = load(f, cfg)
        hold.append((d, prof.derive(cycle_features(d))))
    if auto_duty and hold:
        cfg = replace(cfg, duty_rel=calibrate_duty_rel(hold, prof, cfg))
        log.info("duty_rel calibrated on held-out normal data: %.2f", cfg.duty_rel)
    elif auto_duty:
        log.info("duty_rel = %.2f (no held-out normal files to calibrate it)", cfg.duty_rel)

    ref = pd.concat([c.iloc[1:] for _, c in hold], ignore_index=True) if hold else prof.train
    ref = ref if len(ref) >= 100 else prof.train
    model = train_iforest(prof.train, ref, cfg)
    log.info("Isolation Forest: features %s, threshold %.4f (from %s normal scores)", model["feats"],
             model["thr"], "held-out" if ref is not prof.train else "training")

    cooldown_s = cfg.cooldown_h * 3600
    hold_counts = dict(rule_episodes=0, if_episodes=0, cycles=0)
    for d, c in hold:
        hold_counts["rule_episodes"] += sum(len(v) for v in episodes(all_rule_events(d, c, prof, cfg),
                                                                     cooldown_s).values())
        hold_counts["if_episodes"] += sum(len(v) for v in episodes(iforest_events(c, model, cfg),
                                                                   cooldown_s).values())
        hold_counts["cycles"] += len(c)
    if hold:
        log.info("held-out normal (%d file(s), %d cycles): rule episodes %d, Isolation Forest episodes %d",
                 len(hold), hold_counts["cycles"], hold_counts["rule_episodes"], hold_counts["if_episodes"])

    rows, tables, events = [], {}, {}
    for name, src, start_h in faults:
        d = load(src, cfg)
        if start_h is None and d.fault.any():
            start_h = float(d.t[d.fault.idxmax()] / 3600)
        c = prof.derive(cycle_features(d))
        tables[name] = (d, c, start_h)
        ev = [(r, float(t)) for r, t in all_rule_events(d, c, prof, cfg)]
        events[name] = ev
        if out is not None:
            c.to_csv(out / f"cycles_{name}.csv", index=False)
        rows.append(summarise(name, start_h, ev, iforest_events(c, model, cfg), cfg))
    summary = pd.DataFrame(rows).set_index("fault")
    if out is not None:
        summary.to_csv(out / "detection_summary.csv")
    log.info("detection summary (delay in hours after fault start)\n%s", summary)

    _sensitivity(tables, hold, prof, cfg)
    if plot:
        _plot(tables, prof, cfg, out)
    return dict(summary=summary, holdout=hold_counts, profile=prof, cfg=cfg, events=events)


def _sensitivity(tables: dict, hold: Sequence[tuple[pd.DataFrame, pd.DataFrame]], prof: Profile,
                 cfg: DetectionConfig) -> None:
    """Log, for each rule, the detection delay and held-out false episodes at other thresholds."""
    if not log.isEnabledFor(logging.INFO):
        return
    for name, (d, c, start_h) in tables.items():
        if name not in SWEEP:
            continue
        param, values = SWEEP[name]
        t0 = (start_h or 0.0) * 3600
        for v in values:
            c2 = replace(cfg, **{param: v})
            hits = sorted(t for r, t in all_rule_events(d, c, prof, c2) if r == name and t >= t0)
            fa = sum(len(episodes([e for e in all_rule_events(hd, hc, prof, c2) if e[0] == name],
                                  cfg.cooldown_h * 3600).get(name, [])) for hd, hc in hold)
            log.info("sensitivity %s: %s=%s -> %s%s", name, param, v,
                     f"detected after {(hits[0] - t0) / 3600:.2f} h" if hits else "not detected",
                     f", held-out false episodes: {fa}" if hold else "")


def _plot(tables: dict, prof: Profile, cfg: DetectionConfig, out: Path) -> None:
    """Duty cycle and condenser temperature of each fault recording, saved as a PNG."""
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(len(tables), 2, figsize=(12, 2.4 * len(tables)), sharex=True, squeeze=False)
    for ax_row, (name, (_, c, start_h)) in zip(axes, tables.items()):
        h = c.end_s / 3600
        ax_row[0].plot(h, c.duty_c, ".", ms=4)
        ax_row[0].plot(h, _roll(c, "duty_c", cfg), "-")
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
    fig.tight_layout()
    fig.savefig(out / "detection_features.png", dpi=130)
    plt.close(fig)
