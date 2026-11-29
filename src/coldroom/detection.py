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
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

from coldroom.config import SCENARIOS, DetectionConfig
from coldroom.features import CYCLE_COLS, cycle_features, derive, slope_down
from coldroom.io import DETECTION_ROLES, normalise

log = logging.getLogger(__name__)

Source = str | Path | pd.DataFrame
Event = tuple[str, float]

KNOWN_FAULTS = [name for name in SCENARIOS if name != "normal"]
PROFILE_FEATS = ["t_on_min", "t_off_min", "duty_c", "pulldown_C_min", "T_cond_eff", "T_evap_on"]
IF_FEATS = PROFILE_FEATS


# =============== loading ===============
def load(src: Source, cfg: DetectionConfig) -> pd.DataFrame:
    """Normalised frame (t, T_room, T_cond, T_evap, T_amb, current_A, compressor_on, door, fault, power_ok, seg).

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
    d = d[["t", "T_room", "T_cond", "T_evap", "T_amb", "current_A", "compressor_on", "door", "fault",
           "power_ok", "seg"]]
    d.attrs["dt"] = dt
    return d


# =============== normal profile (robust) ===============
def _stats(df: pd.DataFrame, cols: Sequence[str], cfg: DetectionConfig) -> pd.DataFrame:
    rows = {}
    for f in cols:
        x = df[f].dropna()
        if len(x) == 0:
            rows[f] = dict(median=np.nan, mad_sd=np.nan, std=np.nan, sd_used=np.nan)
            continue
        med = float(x.median())
        mad_sd = 1.4826 * float(np.median(np.abs(x - med)))
        floor = cfg.floor_rel[f] * abs(med) if f in cfg.floor_rel else cfg.floor_abs.get(f, 0.0)
        rows[f] = dict(median=med, mad_sd=mad_sd, std=float(x.std()), sd_used=max(mad_sd, floor))
    return pd.DataFrame(rows).T


def event_flags(c: pd.DataFrame, mu: pd.Series, sd: pd.Series, cfg: DetectionConfig) -> tuple[np.ndarray, np.ndarray]:
    """Per-cycle one-off events: (door left open, power cut)."""
    door = ((c.t_on_min > np.maximum(mu.t_on_min + cfg.k_event * sd.t_on_min, cfg.door_on_ratio * mu.t_on_min)) &
            (c.pulldown_C_min < cfg.door_pull_ratio * mu.pulldown_C_min)).to_numpy()
    cut = (c.t_off_min > mu.t_off_min + cfg.k_event * sd.t_off_min).to_numpy()
    return door, cut


def _during(df: pd.DataFrame, start: np.ndarray, end: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Per interval ``[start, end]``: True if ``mask`` holds on at least one row of ``df`` inside it."""
    t = df.t.to_numpy()
    cum = np.r_[0, np.cumsum(np.asarray(mask, dtype=bool))]
    return cum[np.searchsorted(t, end, "right")] - cum[np.searchsorted(t, start, "left")] > 0


def gate_flags(df: pd.DataFrame | None, c: pd.DataFrame, door: np.ndarray, cut: np.ndarray,
               cfg: DetectionConfig) -> tuple[np.ndarray, np.ndarray]:
    """Apply the direct-sensor gates to the inferred per-cycle (door, cut) flags.

    ``door_contact_gates_cycle_rule``: with a logged door contact, a door flag stays only if the
    contact was open during the cycle. ``mains_gates_cut_rule``: with a logged mains state, a cut
    flag stays only if ``power_ok == 0`` during the cycle's OFF phase. Without ``df`` or the
    column, the flags are unchanged.
    """
    if df is None or len(c) == 0:
        return door, cut
    if cfg.door_contact_gates_cycle_rule and df.door.notna().any():
        door = door & _during(df, c.start_s.to_numpy(), c.end_s.to_numpy(), df.door.fillna(0).to_numpy() > 0.5)
    if cfg.mains_gates_cut_rule and df.power_ok.notna().any():
        cut = cut & _during(df, c.off_start_s.to_numpy(), c.end_s.to_numpy(), df.power_ok.to_numpy() == 0)
    return door, cut


def _disturbed(door: np.ndarray, cut: np.ndarray) -> np.ndarray:
    ev = door | cut
    return ev | np.r_[False, ev[:-1]]           # the event cycle and the recovery cycle after it


@dataclass
class Profile:
    """Learned normal behaviour: robust statistics plus ambient compensation and direct-sensor levels."""

    stats: pd.DataFrame
    use_amb: bool
    slope: float
    amb_mean: float
    troom_hi: float
    cur_off_A: float
    train: pd.DataFrame
    n_removed: int

    @property
    def mu(self) -> pd.Series:
        """Median of each profile feature."""
        return self.stats["median"]

    @property
    def sd(self) -> pd.Series:
        """Spread (robust, floored) of each profile feature."""
        return self.stats["sd_used"]

    def derive(self, c: pd.DataFrame) -> pd.DataFrame:
        """Add the ambient-corrected columns to a cycle table."""
        return derive(c, self.use_amb, self.slope, self.amb_mean)


def learn_profile(tables: Sequence[tuple[pd.DataFrame, pd.DataFrame]], cfg: DetectionConfig) -> Profile:
    """Learn the normal profile from a list of (normalised frame, cycle table) of NORMAL files."""
    pairs = [(d, c.iloc[1:] if cfg.drop_first_cycle else c) for d, c in tables if len(c) > 1]
    parts = [c for _, c in pairs]
    train = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=CYCLE_COLS)
    if len(train) < cfg.min_profile_cycles:
        raise ValueError(f"fewer than {cfg.min_profile_cycles} normal cycles: cannot learn a profile")
    use_amb = bool(train.T_amb_on.notna().all())
    amb_mean = float(train.T_amb_on.mean()) if use_amb else np.nan
    # pass 1: remove one-off disturbances (robust statistics tolerate them), pass 2: final profile
    t1 = derive(train, use_amb, 0.0, amb_mean)
    st1 = _stats(t1, ["t_on_min", "t_off_min", "pulldown_C_min"], cfg)
    door, cut = event_flags(t1, st1["median"], st1["sd_used"], cfg)
    bounds = np.cumsum([0] + [len(c) for c in parts])
    gated = [gate_flags(d, c, door[a:b], cut[a:b], cfg) for (d, c), a, b in zip(pairs, bounds[:-1], bounds[1:])]
    door, cut = np.concatenate([g[0] for g in gated]), np.concatenate([g[1] for g in gated])
    dist = _disturbed(door, cut)
    clean = train[~dist].reset_index(drop=True)
    slope = 0.0
    if use_amb and clean.T_amb_on.std() > cfg.amb_std_min_C and len(clean) >= cfg.min_slope_cycles:
        slope = float(np.polyfit(clean.T_amb_on - amb_mean, clean.duty, 1)[0])
    clean = derive(clean, use_amb, slope, amb_mean)
    stats = _stats(clean, PROFILE_FEATS, cfg)
    hi = [df.T_room[df.t >= c.end_s.iloc[0]].to_numpy() for df, c in tables if len(c)]
    troom_hi = float(np.percentile(np.concatenate(hi), cfg.troom_percentile) + cfg.cut_margin_C)
    cur = pd.concat([df.current_A[df.compressor_on == 1] for df, _ in tables])
    cur_off = cfg.cur_off_frac * float(cur.median()) if cur.notna().any() else np.nan
    return Profile(stats, use_amb, slope, amb_mean, troom_hi, cur_off, clean, int(dist.sum()))


# =============== rules ===============
def _roll(c: pd.DataFrame, col: str, cfg: DetectionConfig) -> np.ndarray:
    s = pd.Series(c[col].to_numpy(), index=pd.to_timedelta(c.end_s.to_numpy(), unit="s"))
    return s.rolling(pd.Timedelta(hours=cfg.window_h), min_periods=cfg.min_cycles).mean().to_numpy()


def drift_windows(c: pd.DataFrame, prof: Profile, cfg: DetectionConfig,
                  df: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per cycle: one-off flags (``door``, ``cut``, gated by :func:`gate_flags` when ``df`` is
    given), ``dist`` (event or recovery cycle) and the ``window_h`` means of the drift rules
    (``duty6``, ``tc6``, ``pd6``) computed without the disturbed cycles."""
    door, cut = gate_flags(df, c, *event_flags(c, prof.mu, prof.sd, cfg), cfg)
    dist = _disturbed(door, cut)
    clean = c.copy()
    clean.loc[dist, ["duty_c", "T_cond_eff", "pulldown_C_min"]] = np.nan   # keep one-offs out of the drift rules
    duty6, tc6, pd6 = (_roll(clean, k, cfg) for k in ("duty_c", "T_cond_eff", "pulldown_C_min"))
    return pd.DataFrame(dict(door=door, cut=cut, dist=dist, duty6=duty6, tc6=tc6, pd6=pd6), index=c.index)


def rule_events(c: pd.DataFrame, prof: Profile, cfg: DetectionConfig,
                df: pd.DataFrame | None = None) -> list[Event]:
    """Cycle-based rules -> list of (rule, time_s at which the alarm can first be raised).

    ``df`` (the recording the cycles come from) enables the direct-sensor gates of the config.
    """
    if len(c) == 0:
        return []
    mu, sd = prof.mu, prof.sd
    w = drift_windows(c, prof, cfg, df)
    door, cut, dist = w.door.to_numpy(), w.cut.to_numpy(), w.dist.to_numpy()
    duty6, tc6, pd6 = w.duty6.to_numpy(), w.tc6.to_numpy(), w.pd6.to_numpy()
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
    run = pd.DataFrame(dict(start_s=[t[a]], off_start_s=[t[a]], end_s=[t[-1]]))
    if s[a] == 0:
        lim = mu.t_off_min + cfg.k_event * sd.t_off_min
        cut = gate_flags(g, run, np.zeros(1, bool), np.array([elapsed > lim]), cfg)[1][0]
        return [("power_cut", t[a] + lim * 60)] if cut else []
    lim = max(mu.t_on_min + cfg.k_event * sd.t_on_min, cfg.door_on_ratio * mu.t_on_min)
    pull = slope_down(t, T, a, len(s))                        # pull-down over the part seen so far
    door = gate_flags(g, run, np.array([elapsed > lim and pull < cfg.door_pull_ratio * mu.pulldown_C_min]),
                      np.zeros(1, bool), cfg)[0][0]
    return [("door_open", t[a] + lim * 60)] if door else []


def direct_events(df: pd.DataFrame, prof: Profile, cfg: DetectionConfig) -> list[Event]:
    """Direct sensors, when present: door contact, compressor current.

    With ``mains_gates_cut_rule`` and a logged mains state, the "no current and warm air" cut
    rule counts only rows with ``power_ok == 0`` (a defrost also stops the compressor and warms
    the air).
    """
    ev, t = [], df.t.to_numpy()
    if df.door.notna().any():
        d = df.door.fillna(0).to_numpy() > 0.5
        edges = np.r_[0, np.flatnonzero(np.diff(d.astype(int))) + 1, len(d)]
        for a, b in zip(edges[:-1], edges[1:]):
            if d[a] and t[b - 1] - t[a] >= cfg.door_min_s:
                ev.append(("door_open", t[a] + cfg.door_min_s))
    if np.isfinite(prof.cur_off_A) and df.current_A.notna().any():
        m = (df.current_A.to_numpy() < prof.cur_off_A) & (df.T_room.to_numpy() > prof.troom_hi)
        if cfg.mains_gates_cut_rule and df.power_ok.notna().any():
            m &= df.power_ok.to_numpy() == 0
        ev += [("power_cut", x * 60.0) for x in np.unique(np.floor(t[m] / 60))]
    return ev


def all_rule_events(df: pd.DataFrame, c: pd.DataFrame, prof: Profile, cfg: DetectionConfig) -> list[Event]:
    """Cycle rules, direct-sensor rules and trailing-run rules together."""
    return rule_events(c, prof, cfg, df) + direct_events(df, prof, cfg) + trailing_events(df, prof, cfg)


# =============== Isolation Forest ===============
def train_iforest(train: pd.DataFrame, ref: pd.DataFrame, cfg: DetectionConfig) -> dict:
    """Isolation Forest on the available features; threshold = ``if_quantile`` of the ``ref`` scores."""
    from sklearn.ensemble import IsolationForest
    from sklearn.preprocessing import StandardScaler
    feats = [f for f in IF_FEATS if train[f].notna().any()]
    fill = train[feats].median()
    scaler = StandardScaler().fit(train[feats].fillna(fill))
    iso = IsolationForest(n_estimators=cfg.if_n_estimators, contamination="auto",
                          random_state=cfg.if_seed)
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


def _n_episodes(ev: Sequence[Event], cfg: DetectionConfig, rule: str | None = None) -> int:
    """Number of alarm episodes in ``ev`` (of one ``rule``, or of all rules)."""
    eps = episodes(ev, cfg.cooldown_h * 3600)
    return len(eps.get(rule, [])) if rule else sum(len(v) for v in eps.values())


def episode_counts(tables: Sequence[tuple[pd.DataFrame, pd.DataFrame]], prof: Profile, model: dict,
                   cfg: DetectionConfig) -> dict[str, int]:
    """Alarm episodes of all rules and of the Isolation Forest on NORMAL ``(frame, derived cycles)``.

    Returns ``rule_episodes``, ``if_episodes`` and ``cycles`` summed over the tables.
    """
    counts = dict(rule_episodes=0, if_episodes=0, cycles=0)
    for d, c in tables:
        counts["rule_episodes"] += _n_episodes(all_rule_events(d, c, prof, cfg), cfg)
        counts["if_episodes"] += _n_episodes(iforest_events(c, model, cfg), cfg)
        counts["cycles"] += len(c)
    return counts


def _rule_episodes(hold: Sequence[tuple[pd.DataFrame, pd.DataFrame]], prof: Profile, cfg: DetectionConfig,
                   rule: str) -> int:
    """Alarm episodes of one rule over the held-out NORMAL recordings."""
    return sum(_n_episodes(all_rule_events(df, c, prof, cfg), cfg, rule) for df, c in hold)


def calibrate_duty_rel(hold: Sequence[tuple[pd.DataFrame, pd.DataFrame]], prof: Profile,
                       cfg: DetectionConfig) -> float:
    """Smallest duty_rel with no fouled-condenser alarm on held-out NORMAL data."""
    for rel in cfg.duty_rel_candidates:
        if _rule_episodes(hold, prof, replace(cfg, duty_rel=rel), "fouled_condenser") == 0:
            return rel
    warnings.warn(f"duty_rel: every candidate up to {cfg.duty_rel_candidates[-1]} gives false alarms "
                  "on the held-out normal data")
    return cfg.duty_rel_candidates[-1]


# =============== pipeline ===============
def run_pipeline(normal: Sequence[Source], faults: Sequence[tuple[str, Source, float | None]],
                 holdout: Sequence[Source], cfg: DetectionConfig, auto_duty: bool = False,
                 out: Path | None = None, plot: bool = False, sensitivity: bool = False) -> dict:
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
        sensitivity: also return the table of detection delay and held-out false episodes of each
            rule at the alternative thresholds of ``cfg.sweep`` (informational; not used to tune).

    Returns:
        ``summary`` (frame indexed by fault), ``holdout`` (counts), ``profile``, ``cfg`` (with the
        calibrated ``duty_rel``), ``events`` (fault -> list of ``(rule, t_s)``) and ``iforest``
        (the trained forest, for :func:`episode_counts` on other normal data); plus
        ``sensitivity`` (frame) when requested.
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
    if len(prof.train) < cfg.warn_cycles:
        log.warning("fewer than %d normal cycles - the profile and the Isolation Forest are unreliable", cfg.warn_cycles)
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
    ref = ref if len(ref) >= cfg.min_ref_cycles else prof.train
    model = train_iforest(prof.train, ref, cfg)
    log.info("Isolation Forest: features %s, threshold %.4f (from %s normal scores)", model["feats"],
             model["thr"], "held-out" if ref is not prof.train else "training")

    hold_counts = episode_counts(hold, prof, model, cfg)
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

    sens = _sensitivity(tables, hold, prof, cfg) if sensitivity else None
    if plot:
        _plot(tables, prof, cfg, out)
    res = dict(summary=summary, holdout=hold_counts, profile=prof, cfg=cfg, events=events, iforest=model)
    if sensitivity:
        res["sensitivity"] = sens
    return res


def _sensitivity(tables: dict, hold: Sequence[tuple[pd.DataFrame, pd.DataFrame]], prof: Profile,
                 cfg: DetectionConfig) -> pd.DataFrame:
    """Per rule and alternative threshold: detection delay (h) and held-out false episodes."""
    rows = []
    for name, (d, c, start_h) in tables.items():
        if name not in cfg.sweep:
            continue
        param, values = cfg.sweep[name]
        t0 = (start_h or 0.0) * 3600
        for v in values:
            c2 = replace(cfg, **{param: v})
            hits = sorted(t for r, t in all_rule_events(d, c, prof, c2) if r == name and t >= t0)
            rows.append(dict(fault=name, param=param, value=v,
                             delay_h=round((hits[0] - t0) / 3600, 2) if hits else None,
                             holdout_false_episodes=_rule_episodes(hold, prof, c2, name) if hold else None))
    return pd.DataFrame(rows, columns=["fault", "param", "value", "delay_h", "holdout_false_episodes"])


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
