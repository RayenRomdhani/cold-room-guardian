"""Unified evaluation on the digital twin: the headline numbers of the report.

* Detection campaign (rules and Isolation Forest): detection rate, delay distribution, false
  alarms per 7 days on held-out normal runs (:func:`detection_campaign`, :func:`campaign_summary`).
* Twin detection thresholds calibrated on NORMAL runs only (:func:`calibrate_detection`).
* Safe time after a power cut, for the air (legacy Mc method) and for the product (virtual
  product probe, :mod:`coldroom.product`), against the twin truth (:func:`safetime_on_twin`).
* PCM table (legacy step-3 metrics plus the PCM state at the cut, :func:`pcm_table`).
* Ablation over the v2 physics switches, with the team's v1 twin as comparison row
  (:func:`ablation_table`).

``twin="v2"`` (headline) is :mod:`coldroom.twin_v2` with ``features`` (default all on);
``twin="v1"`` is the team's model :mod:`coldroom.twin` (``features`` ignored). Every recording a
detector or forecaster sees goes through the common CSV (``write_common`` -> ``read_common``,
3 decimals) like a logged file; ground truth is taken from the unrounded frames.
"""
from __future__ import annotations

import tempfile
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import fields, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from coldroom import detection, product, safetime, twin_v2
from coldroom import twin as twin_v1
from coldroom.config import (DETECTION_TWIN, EVALUATION, FAULTS, LIMITS, LUMPED_PROBE, PCM,
                             PRODUCT_PROBE, ROOM, V2_PARAMS, DetectionConfig, EvaluationConfig,
                             ProductProbeConfig, SafeTimeConfig, TwinFeatures)
from coldroom.features import cycle_features
from coldroom.io import read_common, write_common

TWINS = ("v2", "v1")
METHODS = ("rules", "iforest")
#: Twin columns a real logger would not have (ground truth and labels).
TRUTH_COLUMNS = ("T_room_true", "T_prod_true", "T_pcm", "melt_frac", "P_el_W", "scenario", "fault_active")
#: Product limits evaluated (headline first).
EVAL_LIMITS = (LIMITS.T_high, LIMITS.T_low)


# =============== twin runs ===============
def simulate_runs(twin: str, scenario: str, n: int, seed: int,
                  features: TwinFeatures = TwinFeatures(), **kw) -> list[pd.DataFrame]:
    """``n`` runs of one scenario on the chosen twin (unrounded frames with ground truth).

    v2: one batch, run ``i`` = child ``i`` of ``SeedSequence(seed)``. v1: ``seed + i``; the v1
    frames get ``T_prod_true = T_room_true`` (lumped room: the product is the room) and
    ``P_el_W = V_supply * PF * current_A`` (the v2 definition with ``cop_power`` off).
    ``kw`` goes to the simulator (``pcm_kg``, ``hours``, ``onset_h``, ``cut_h``).
    """
    if twin == "v2":
        return twin_v2.simulate_batch(scenario, n, seed=seed, features=features, **kw)
    if twin != "v1":
        raise ValueError(f"unknown twin '{twin}', choose from {TWINS}")
    frames = []
    for i in range(n):
        f = twin_v1.simulate(scenario, seed=seed + i, **kw)
        f["T_prod_true"] = f["T_room_true"]
        f["P_el_W"] = V2_PARAMS.V_supply * V2_PARAMS.PF * f["current_A"]
        frames.append(f)
    return frames


def as_logged(frames: Sequence[pd.DataFrame]) -> list[pd.DataFrame]:
    """Frames after a common-CSV round trip (what a logged file gives the analysis).

    Ground-truth columns (:data:`TRUTH_COLUMNS`) are not logged. Values are rounded to the
    3 decimals of ``write_common``'s default format before writing (same numbers read back,
    about twice as fast as formatting every cell).
    """
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, f in enumerate(frames):
            path = Path(tmp) / f"run_{i}.csv"
            write_common(f.drop(columns=[c for c in TRUTH_COLUMNS if c in f.columns]).round(3), path,
                         float_format=None)
            out.append(read_common(path))
    return out


def probe_for(twin: str, features: TwinFeatures = TwinFeatures()) -> ProductProbeConfig:
    """Virtual-probe settings matching the twin's product definition (lag only with a product node)."""
    return PRODUCT_PROBE if twin == "v2" and features.two_node else LUMPED_PROBE


def energy_kwh_per_day(raw: pd.DataFrame) -> float:
    """Electrical energy of a twin frame (``P_el_W``) in kWh per day."""
    dt = float(np.median(np.diff(raw.t_s.to_numpy(float))))
    return float(raw.P_el_W.sum() * dt / 3.6e6 / (len(raw) * dt / 86400.0))


def _normal_sets(twin: str, features: TwinFeatures, ecfg: EvaluationConfig
                 ) -> tuple[list[pd.DataFrame], list[pd.DataFrame]]:
    """Unrounded (profile normal runs, held-out normal runs)."""
    normal = simulate_runs(twin, "normal", ecfg.n_normal, ecfg.normal_seed, features, hours=ecfg.normal_h)
    hold = simulate_runs(twin, "normal", ecfg.n_holdout, ecfg.holdout_seed, features, hours=ecfg.holdout_h)
    return normal, hold


# =============== detection ===============
def _campaign(twin: str, features: TwinFeatures, n_seeds: int, onsets_h: Sequence[float],
              cfg: DetectionConfig, ecfg: EvaluationConfig) -> tuple[pd.DataFrame, dict]:
    """Campaign rows plus per-run twin facts (normal kWh/day, true product time of the cuts)."""
    normal_raw, hold_raw = _normal_sets(twin, features, ecfg)
    extras = {"kwh_per_day": [energy_kwh_per_day(f) for f in normal_raw], "prod_8C_min": []}
    normal, hold = as_logged(normal_raw), as_logged(hold_raw)
    del normal_raw, hold_raw
    hold_days = ecfg.n_holdout * ecfg.holdout_h / 24.0
    rows = []
    for k, onset in enumerate(onsets_h):
        hours = onset + FAULTS.duration_h - FAULTS.onset_h          # same time after the onset
        runs = {}
        for j, name in enumerate(detection.KNOWN_FAULTS):
            raw = simulate_runs(twin, name, n_seeds, ecfg.fault_seed + 1000 * k + 100 * j, features,
                                hours=hours, onset_h=onset)
            if name == "power_cut":
                extras["prod_8C_min"] += [safetime.true_safe_time(f, LIMITS.T_high, col="T_prod_true")
                                          for f in raw]
            runs[name] = as_logged(raw)
        for i in range(n_seeds):
            faults = [(name, runs[name][i], onset) for name in detection.KNOWN_FAULTS]
            res = detection.run_pipeline(normal, faults, hold, cfg, auto_duty=False)
            for name, s in res["summary"].iterrows():
                rows.append(dict(
                    fault=name, seed=i, onset_h=onset,
                    rule_detected=bool(s.rule_detected), rule_delay_h=s.rule_delay_h,
                    rule_false_before=int(s.false_alarms_before), other_rules_after=s.other_rules_after,
                    iforest_detected=bool(s.iforest_detected), iforest_delay_h=s.iforest_delay_h,
                    iforest_false_before=int(s.iforest_false_before),
                    holdout_rule_episodes=res["holdout"]["rule_episodes"],
                    holdout_if_episodes=res["holdout"]["if_episodes"],
                    holdout_days=hold_days, pre_onset_days=onset / 24.0))
    df = pd.DataFrame(rows)
    df[["rule_delay_h", "iforest_delay_h"]] = df[["rule_delay_h", "iforest_delay_h"]].astype(float)
    return df, extras


def detection_campaign(n_seeds: int = 20, onsets_h: Sequence[float] = (12.0,),
                       cfg: DetectionConfig | None = None, twin: str = "v2",
                       features: TwinFeatures = TwinFeatures(),
                       ecfg: EvaluationConfig = EVALUATION) -> pd.DataFrame:
    """Monte-Carlo detection campaign on the twin, one row per (fault, seed, onset).

    The normal profile is learned from ``ecfg.n_normal`` normal runs (``normal_h`` h), false
    alarms are counted on ``ecfg.n_holdout`` held-out normal runs (``holdout_h`` h), which also
    set the Isolation Forest threshold. Every fault run lasts until 36 h after its onset.
    Thresholds are fixed (``auto_duty`` off): ``cfg`` None uses :func:`twin_config` (thresholds
    calibrated on that twin's normal runs only).

    Returns:
        Columns ``fault, seed, onset_h, rule_detected, rule_delay_h, rule_false_before,
        other_rules_after, iforest_detected, iforest_delay_h, iforest_false_before,
        holdout_rule_episodes, holdout_if_episodes, holdout_days, pre_onset_days``.
    """
    return _campaign(twin, features, n_seeds, onsets_h, cfg or twin_config(twin, features, ecfg), ecfg)[0]


@lru_cache(maxsize=32)
def twin_config(twin: str = "v2", features: TwinFeatures = TwinFeatures(),
                ecfg: EvaluationConfig = EVALUATION) -> DetectionConfig:
    """Detection thresholds for a twin variant, calibrated on its NORMAL runs (:func:`calibrate_detection`).

    The headline case (v2, all features, default evaluation settings) returns the frozen
    :data:`DETECTION_TWIN`, which a test checks against a fresh calibration.
    """
    if twin == "v2" and features == TwinFeatures() and ecfg == EVALUATION:
        return DETECTION_TWIN
    return calibrate_detection(twin, features, ecfg=ecfg)[0]


def campaign_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Per fault and method (``rules``, ``iforest``): detection rate, median / P90 delay (h),
    false alarms per 7 days on the held-out normal runs and before the onsets, cross-firing rate."""
    out = []
    for fault, g in df.groupby("fault", sort=False):
        for method, pre in (("rules", "rule"), ("iforest", "iforest")):
            delay = g[f"{pre}_delay_h"].dropna()
            hold_ep = g["holdout_rule_episodes" if method == "rules" else "holdout_if_episodes"]
            out.append(dict(
                fault=fault, method=method, n_runs=len(g),
                detection_rate=float(g[f"{pre}_detected"].mean()),
                median_delay_h=float(delay.median()) if len(delay) else np.nan,
                p90_delay_h=float(delay.quantile(0.9)) if len(delay) else np.nan,
                false_per_7d_holdout=float((hold_ep / g.holdout_days).mean() * 7),
                false_per_7d_pre_onset=float(g[f"{pre}_false_before"].sum() / g.pre_onset_days.sum() * 7),
                cross_fire_rate=float((g.other_rules_after != "-").mean()) if method == "rules" else np.nan))
    return pd.DataFrame(out).set_index(["fault", "method"])


def _episodes_of(tables: Sequence[tuple[pd.DataFrame, pd.DataFrame]], normal: Sequence,
                 cfg: DetectionConfig, rule: str) -> int:
    """Episodes of ``rule`` on normal ``tables`` with a profile learned from ``normal`` under ``cfg``."""
    prof = detection.learn_profile(normal, cfg)
    n = 0
    for d, c in tables:
        ev = detection.all_rule_events(d, prof.derive(c), prof, cfg)
        n += len(detection.episodes(ev, cfg.cooldown_h * 3600).get(rule, []))
    return n


def calibrate_detection(twin: str = "v2", features: TwinFeatures = TwinFeatures(),
                        base: DetectionConfig = DetectionConfig(),
                        ecfg: EvaluationConfig = EVALUATION) -> tuple[DetectionConfig, pd.DataFrame]:
    """Twin detection thresholds from NORMAL data only (never fault data).

    For each ``(parameter, rule, candidates)`` of ``ecfg.calibration``, in order, the first
    candidate (most sensitive first) giving zero episodes of that rule on the ``n_calib``
    calibration normal runs is kept (the last candidate, with a warning, if none does). The
    profile is learned from the same normal runs as the campaign; the calibration runs are
    separate from the held-out runs, so the campaign's false-alarm count stays out of sample.

    Returns:
        ``(calibrated config, log)``; the log has one row per tried value
        (``param, value, rule, episodes, kept``).
    """
    normal_raw, _ = _normal_sets(twin, features, ecfg)
    calib_raw = simulate_runs(twin, "normal", ecfg.n_calib, ecfg.calib_seed, features, hours=ecfg.calib_h)

    def tables(frames: Sequence[pd.DataFrame]) -> list[tuple[pd.DataFrame, pd.DataFrame]]:
        loaded = [detection.load(f, base) for f in as_logged(frames)]
        return [(d, cycle_features(d)) for d in loaded]

    normal, calib = tables(normal_raw), tables(calib_raw)
    cfg, rows = base, []
    for param, rule, candidates in ecfg.calibration:
        for value in candidates:
            n = _episodes_of(calib, normal, replace(cfg, **{param: value}), rule)
            rows.append(dict(param=param, value=value, rule=rule, episodes=n, kept=n == 0))
            if n == 0:
                break
        else:
            warnings.warn(f"{param}: every candidate gives {rule} episodes on the calibration normal runs")
            rows[-1]["kept"] = True
        cfg = replace(cfg, **{param: rows[-1]["value"]})
    return cfg, pd.DataFrame(rows)


# =============== safe time ===============
def history_tau(twin: str = "v2", features: TwinFeatures = TwinFeatures(),
                cfg: SafeTimeConfig = SafeTimeConfig(), ecfg: EvaluationConfig = EVALUATION) -> dict:
    """tau learned (:func:`coldroom.safetime.estimate_tau`) from a logged normal history of the twin."""
    raw = simulate_runs(twin, "normal", 1, ecfg.history_seed, features, hours=ecfg.history_h)
    return safetime.estimate_tau(safetime.load(as_logged(raw)[0], cfg), cfg)


def _at_cut(raw: pd.DataFrame) -> pd.Series:
    """Twin row at the first instant without mains power."""
    return raw.iloc[int(np.flatnonzero(raw.mains_ok.to_numpy() == 0)[0])]


def _air_key(t_lim: float) -> str:
    return f"air_{t_lim:g}C"


def safetime_on_twin(offsets_min: Sequence[int] = range(0, 80, 5), twin: str = "v2",
                     features: TwinFeatures = TwinFeatures(), cases: Mapping[str, float] | None = None,
                     cfg: SafeTimeConfig = SafeTimeConfig(), ecfg: EvaluationConfig = EVALUATION,
                     limits: Sequence[float] = EVAL_LIMITS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Safe-time sweep over cut-start offsets: air (legacy Mc) and product forecasts vs the twin truth.

    Cut at ``safetime_onset_h + offset`` lasting ``safetime_cut_h`` (``cases``: name -> kg of ice,
    default ``PCM.cases``). tau comes from :func:`history_tau`. Forecasts use the logged
    recording (the live API reads only the first ``window_min`` of the cut); truths use the
    unrounded twin: ``T_room_true`` for the air, ``T_prod_true`` for the product.

    Returns:
        ``(sweep, stats)``. Sweep: one row per (offset, case) with the PCM state at the cut and,
        per limit L, ``air_<L>C_Mc_min``, ``air_<L>C_true_min``, ``prod_<L>C_min``,
        ``prod_<L>C_lo_min``, ``prod_<L>C_hi_min``, ``prod_<L>C_true_min``, ``prod_<L>C_in_band``.
        Stats: :func:`safetime_stats`.
    """
    cases = PCM.cases if cases is None else cases
    tau = history_tau(twin, features, cfg, ecfg)
    probe = probe_for(twin, features)
    rows = []
    for off in offsets_min:
        onset = ecfg.safetime_onset_h + off / 60.0
        for j, (name, m) in enumerate(cases.items()):
            raw = simulate_runs(twin, "power_cut", 1, ecfg.safetime_seed + 1000 * j + int(off), features,
                                pcm_kg=m, onset_h=onset, cut_h=ecfg.safetime_cut_h,
                                hours=onset + ecfg.safetime_cut_h)[0]
            df = safetime.load(as_logged([raw])[0], cfg)
            t_c, _, _ = safetime.find_cut(df, cfg)
            cut = _at_cut(raw)
            row = dict(case=name, pcm_kg=m, offset_min=off, tau_h=tau["tau"] / 3600,
                       T_air_at_cut=cut.T_room_true, T_prod_at_cut=cut.T_prod_true,
                       T_pcm_at_cut=cut.T_pcm, melt_frac_at_cut=cut.melt_frac)
            pf = product.product_forecast(df, t_c, m, tau, cfg, probe, limits)
            row.update(P0_C=pf["P0_C"], status=pf["status"])
            for lim in limits:
                a, p = _air_key(lim), product.key(lim)
                row[f"{a}_Mc_min"] = safetime.forecast(df, t_c, m, tau, replace(cfg, t_lim=lim))["Mc_min"]
                row[f"{a}_true_min"] = safetime.true_safe_time(raw, lim)
                for s in ("", "_lo", "_hi"):
                    row[f"{p}{s}_min"] = pf[f"{p}{s}_min"]
                truth = safetime.true_safe_time(raw, lim, col="T_prod_true")
                row[f"{p}_true_min"] = truth
                row[f"{p}_in_band"] = bool(pf[f"{p}_lo_min"] <= truth <= pf[f"{p}_hi_min"])
            rows.append(row)
    sw = pd.DataFrame(rows)
    return sw, safetime_stats(sw, cfg, limits)


def safetime_stats(sw: pd.DataFrame, cfg: SafeTimeConfig = SafeTimeConfig(),
                   limits: Sequence[float] = EVAL_LIMITS) -> pd.DataFrame:
    """Per case, target (air Mc / product) and limit: error statistics vs the twin truth (minutes).

    As in :func:`coldroom.safetime.sweep_stats`, only cuts whose true time is at least
    ``window_min`` count (the limit must not be reached inside the measurement window); a
    limit not reached within the cut (true time NaN) is left out too. Error = estimate - truth,
    positive = optimistic. ``band_coverage`` (product only): share of valid cuts with the truth
    inside ``[lo, hi]``.
    """
    out = []
    for name in sw.case.unique():
        g = sw[sw.case == name]
        for lim in limits:
            for target, est_col, true_col in (("air", f"{_air_key(lim)}_Mc_min", f"{_air_key(lim)}_true_min"),
                                              ("product", f"{product.key(lim)}_min",
                                               f"{product.key(lim)}_true_min")):
                v = g[g[true_col] >= cfg.window_min]
                e = (v[est_col] - v[true_col]).replace([np.inf, -np.inf], np.nan).dropna()
                row = dict(case=name, target=target, limit_C=lim, n_valid=len(e), n_total=len(g),
                           bias_min=e.mean(), MAE_min=e.abs().mean(), P90_abs_min=e.abs().quantile(0.9),
                           worst_optimistic_min=max(e.max(), 0.0) if len(e) else np.nan,
                           pct_optimistic=100.0 * float((e > 0).mean()) if len(e) else np.nan,
                           band_coverage=np.nan)
                if target == "product" and len(v):
                    row["band_coverage"] = float(v[f"{product.key(lim)}_in_band"].mean())
                out.append(row)
    return pd.DataFrame(out).set_index(["case", "target", "limit_C"])


# =============== PCM table ===============
def cut_metrics(raw: pd.DataFrame, name: str, m: float, onset_h: float = PCM.onset_h,
                cut_h: float = PCM.cut_h, pre_start_h: float = EVALUATION.pcm_pre_start_h) -> dict:
    """Legacy step-3 ``cut_metrics`` on a twin frame, plus product times and the PCM state at the cut.

    Times are minutes after the cut start until the true air (``safe_time_*``) or product
    (``product_safe_time_*``) first exceeds the limit during the cut (``>``, as legacy).
    """
    t0, t1 = onset_h * 3600, (onset_h + cut_h) * 3600
    cut = raw[(raw.t_s >= t0) & (raw.t_s < t1)]

    def first_exceed(col: str, th: float) -> float:
        seg = cut[cut[col] > th]
        return (seg.t_s.iloc[0] - t0) / 60 if len(seg) else np.nan

    melted = cut[cut.melt_frac >= 1.0]
    back = raw[(raw.t_s >= t1) & (raw.T_room_true <= ROOM.T_set + ROOM.band)]
    pre = raw[(raw.t_s >= pre_start_h * 3600) & (raw.t_s < t0)]
    return dict(
        case=name, pcm_kg=m,
        T_start_cut=cut.T_room_true.iloc[0],
        safe_time_min=first_exceed("T_room_true", LIMITS.T_low),
        safe_time_8C_min=first_exceed("T_room_true", LIMITS.T_high),
        full_melt_min=(melted.t_s.iloc[0] - t0) / 60 if len(melted) else np.nan,
        melt_frac_end_cut=cut.melt_frac.iloc[-1],
        T_end_of_cut=cut.T_room_true.iloc[-1],
        recovery_h=(back.t_s.iloc[0] - t1) / 3600 if len(back) else np.nan,
        duty_before_cut=pre.compressor_on.mean(),
        product_safe_time_min=first_exceed("T_prod_true", LIMITS.T_low),
        product_safe_time_8C_min=first_exceed("T_prod_true", LIMITS.T_high),
        T_pcm_at_cut=cut.T_pcm.iloc[0], melt_frac_at_cut=cut.melt_frac.iloc[0])


def pcm_table(twin: str = "v2", features: TwinFeatures = TwinFeatures(),
              cfg: SafeTimeConfig = SafeTimeConfig(), ecfg: EvaluationConfig = EVALUATION) -> pd.DataFrame:
    """PCM cases of legacy step 3 (``PCM.cases``, 24 h, 4 h cut at 12 h) on the twin.

    :func:`cut_metrics` per case, plus the legacy air forecast ``Mc_8C_min`` (live API, logged
    data) and its error vs the true air time. Mc assumes fully frozen ice at the cut, so it is
    optimistic when the ice is already partly melted; ``mc_note`` flags those cases.
    """
    tau = history_tau(twin, features, cfg, ecfg)
    rows = []
    for name, m in PCM.cases.items():
        raw = simulate_runs(twin, "power_cut", 1, ecfg.pcm_seed, features, pcm_kg=m,
                            hours=PCM.duration_h, onset_h=PCM.onset_h, cut_h=PCM.cut_h)[0]
        row = cut_metrics(raw, name, m)
        df = safetime.load(as_logged([raw])[0], cfg)
        t_c, _, _ = safetime.find_cut(df, cfg)
        mc = safetime.forecast(df, t_c, m, tau, replace(cfg, t_lim=LIMITS.T_high))["Mc_min"]
        row.update(Mc_8C_min=mc, Mc_8C_err_min=mc - safetime.true_safe_time(raw, LIMITS.T_high))
        frac = row["melt_frac_at_cut"]
        row["mc_note"] = (f"ice {100 * frac:.1f} % melted at the cut: Mc assumes fully frozen ice (optimistic)"
                          if m > 0 and frac > 0 else "")
        rows.append(row)
    return pd.DataFrame(rows)


# =============== ablation ===============
def ablation_variants() -> list[str]:
    """Ablation rows: full v2, the team's v1, then v2 with each TwinFeatures switch off."""
    return ["v2", "v1"] + [f"v2 without {f.name}" for f in fields(TwinFeatures)]


def _variant(name: str) -> tuple[str, TwinFeatures]:
    """(twin, features) of an ablation row name."""
    if name in TWINS:
        return name, TwinFeatures()
    flag = name.removeprefix("v2 without ")
    if flag not in {f.name for f in fields(TwinFeatures)}:
        raise ValueError(f"unknown ablation variant '{name}', choose from {ablation_variants()}")
    return "v2", replace(TwinFeatures(), **{flag: False})


def ablation_table(n_seeds: int = 3, variants: Sequence[str] | None = None,
                   cfg: DetectionConfig | None = None, ecfg: EvaluationConfig = EVALUATION) -> pd.DataFrame:
    """One row per twin variant (:func:`ablation_variants`).

    Each variant's detector is calibrated on that variant's own normal runs
    (:func:`twin_config`, as a commissioning on normal data would do) unless ``cfg`` is given.

    Columns: rule and Isolation Forest detection rates over the four faults, rule false alarms
    per 7 days on the held-out normal runs, kWh/day of the normal runs, and the true product
    time to 8 degC of the campaign's power cuts (3 h, no PCM; mean over the cuts that reach it,
    ``product_8C_censored`` = cuts that do not).
    """
    rows = []
    for name in variants or ablation_variants():
        twin, feats = _variant(name)
        df, extras = _campaign(twin, feats, n_seeds, (FAULTS.onset_h,), cfg or twin_config(twin, feats, ecfg),
                               ecfg)
        prod = np.array(extras["prod_8C_min"], dtype=float)
        rows.append(dict(
            variant=name,
            rule_detection_rate=float(df.rule_detected.mean()),
            iforest_detection_rate=float(df.iforest_detected.mean()),
            rule_false_per_7d_holdout=float((df.holdout_rule_episodes / df.holdout_days).mean() * 7),
            kwh_per_day_normal=float(np.mean(extras["kwh_per_day"])),
            product_safe_time_8C_min=float(np.nanmean(prod)) if np.isfinite(prod).any() else np.nan,
            product_8C_censored=int(np.isnan(prod).sum())))
    return pd.DataFrame(rows).set_index("variant")
