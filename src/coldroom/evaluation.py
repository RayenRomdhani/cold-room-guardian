"""Unified evaluation on the digital twin: the headline numbers of the report.

* Detection campaign (rules and Isolation Forest): detection rate, delay distribution, false
  alarms per 7 days on a fresh normal test block, with a 95 % upper bound
  (:func:`detection_campaign`, :func:`campaign_summary`).
* Twin detection thresholds from NORMAL runs only (:func:`calibrate_detection`).
* Safe time after a power cut, for the air (legacy Mc) and for the product (virtual product
  probe and two-node forecast, :mod:`coldroom.product`), against the twin truth, with an
  empirical error margin fitted on separate cuts (:func:`safetime_on_twin`); PCM gain on the
  food (:func:`pcm_gain_table`).
* PCM table (legacy step-3 metrics plus the PCM state at the cut, :func:`pcm_table`).
* Ablation over the v2 physics switches, with the team's v1 twin as comparison row
  (:func:`ablation_table`).

``twin="v2"`` (headline) is :mod:`coldroom.twin_v2` with ``features`` (default all on); run ``i``
of a set is child ``i`` of ``numpy.random.SeedSequence(seed)``. ``twin="v1"`` is the team's model
:mod:`coldroom.twin` (``features`` ignored); run ``i`` uses ``seed + i``. Seed blocks never
overlap (:meth:`coldroom.config.EvaluationConfig.seed_blocks`). Every recording a detector or
forecaster sees goes through the common CSV (``write_common`` -> ``read_common``, 3 decimals)
like a logged file; ground truth is taken from the unrounded frames.

Ambient: the device design has a 4th DS18B20 on the 1-Wire bus as ambient probe.
``ambient="probe"`` (headline) logs the twin's ``T_out`` through the same noise and DS18B20
quantisation as the other probes; ``ambient="fallback"`` drops it, so the safe-time code uses
``SafeTimeConfig.t_out`` (25 degC).
"""
from __future__ import annotations

import tempfile
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import chi2

from coldroom import detection, product, safetime, twin_v2
from coldroom import twin as twin_v1
from coldroom.config import (DETECTION_TWIN, EVALUATION, FAULTS, LIMITS, LUMPED_PROBE, PCM,
                             PRODUCT_PROBE, ROOM, TWIN_RULES, V2_PARAMS, DetectionConfig,
                             EvaluationConfig, FaultParams, ProductProbeConfig, SafeTimeConfig, TwinFeatures)
from coldroom.features import cycle_features
from coldroom.io import read_common, write_common

TWINS = ("v2", "v1")
AMBIENTS = ("probe", "fallback")
METHODS = ("rules", "iforest")
#: Twin columns a real logger would not have (ground truth and labels).
TRUTH_COLUMNS = ("T_room_true", "T_prod_true", "T_pcm", "melt_frac", "P_el_W", "scenario", "fault_active")
#: Product limits evaluated (headline first).
EVAL_LIMITS = (LIMITS.T_high, LIMITS.T_low)
Tables = list[tuple[pd.DataFrame, pd.DataFrame]]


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


def with_ambient(raw: pd.DataFrame, ambient: str, seed: int, twin: str = "v2",
                 features: TwinFeatures = TwinFeatures(), ecfg: EvaluationConfig = EVALUATION) -> pd.DataFrame:
    """The twin frame as the device logs its ambient (``T_out``).

    ``"probe"``: ``T_out`` + N(0, ``ROOM.NOISE_T``) noise (generator ``[seed, ambient_stream]``),
    then the DS18B20 quantisation of the v2 twin (v1 has none). ``"fallback"``: no ``T_out``.
    """
    if ambient == "fallback":
        return raw.drop(columns=["T_out"])
    if ambient != "probe":
        raise ValueError(f"unknown ambient '{ambient}', choose from {AMBIENTS}")
    rng = np.random.default_rng([seed, ecfg.ambient_stream])
    meas = raw.T_out.to_numpy(float) + rng.normal(0.0, ROOM.NOISE_T, len(raw))
    feats = features if twin == "v2" else TwinFeatures.v1()
    return raw.assign(T_out=twin_v2.quantise(meas, feats, V2_PARAMS))


def probe_for(twin: str, features: TwinFeatures = TwinFeatures()) -> ProductProbeConfig:
    """Virtual-probe settings matching the twin's product definition (two nodes only on v2 with two_node)."""
    return PRODUCT_PROBE if twin == "v2" and features.two_node else LUMPED_PROBE


def energy_kwh_per_day(raw: pd.DataFrame) -> float:
    """Electrical energy of a twin frame (``P_el_W``) in kWh per day."""
    dt = float(np.median(np.diff(raw.t_s.to_numpy(float))))
    return float(raw.P_el_W.sum() * dt / 3.6e6 / (len(raw) * dt / 86400.0))


@lru_cache(maxsize=48)
def normal_block(twin: str, features: TwinFeatures, n: int, seed: int,
                 hours: float) -> tuple[tuple[pd.DataFrame, ...], tuple[float, ...]]:
    """Logged normal runs of one seed block and their kWh/day (cached: the profile, holdout,
    calibration and test blocks are shared by the calibration, the campaign and the ablation)."""
    raw = simulate_runs(twin, "normal", n, seed, features, hours=hours)
    return tuple(as_logged(raw)), tuple(energy_kwh_per_day(f) for f in raw)


def _tables(frames: Sequence[pd.DataFrame], cfg: DetectionConfig) -> Tables:
    """(normalised frame, raw cycle table) of logged recordings."""
    loaded = [detection.load(f, cfg) for f in frames]
    return [(d, cycle_features(d)) for d in loaded]


# =============== calibration ===============
@dataclass(frozen=True)
class Calibration:
    """Twin detection thresholds and how they were obtained."""

    cfg: DetectionConfig
    log: pd.DataFrame                 # one row per tried / derived value
    uncalibrated: tuple[str, ...]     # parameters normal data could not set (kept at the last candidate)


def _episodes_of(tables: Tables, normal: Tables, cfg: DetectionConfig, rule: str) -> int:
    """Episodes of ``rule`` on normal ``tables`` with a profile learned from ``normal`` under ``cfg``."""
    prof = detection.learn_profile(normal, cfg)
    n = 0
    for d, c in tables:
        ev = detection.all_rule_events(d, prof.derive(c), prof, cfg)
        n += len(detection.episodes(ev, cfg.cooldown_h * 3600).get(rule, []))
    return n


def _leak_windows(tables: Tables, normal: Tables, cfg: DetectionConfig) -> pd.DataFrame:
    """Normal 6-h windows of non-disturbed cycles: T_cond deviation ``dtc`` and leak statistic
    ``z = min(duty z, pull-down z)`` (the leak rule fires when ``z > k_leak``)."""
    prof = detection.learn_profile(normal, cfg)
    mu, sd = prof.mu, prof.sd
    parts = []
    for d, c in tables:
        w = detection.drift_windows(prof.derive(c), prof, cfg, d)
        w = w[~w.dist & w[["duty6", "tc6", "pd6"]].notna().all(axis=1)]
        parts.append(pd.DataFrame(dict(
            dtc=w.tc6 - mu.T_cond_eff,
            z=np.minimum((w.duty6 - mu.duty_c) / sd.duty_c, (mu.pulldown_C_min - w.pd6) / sd.pulldown_C_min))))
    return pd.concat(parts, ignore_index=True)


def calibrate_detection(twin: str = "v2", features: TwinFeatures = TwinFeatures(),
                        base: DetectionConfig = TWIN_RULES, ecfg: EvaluationConfig = EVALUATION) -> Calibration:
    """Twin detection thresholds from NORMAL data only (never fault data).

    1. Grid (``ecfg.calibration``), in order: for each ``(parameter, rule, candidates)`` the first
       candidate (most sensitive first) with zero episodes of that rule on the ``n_calib``
       calibration runs is kept; if none, the last one, and the parameter is listed as
       uncalibrated.
    2. Leak rule from the calibration windows (:func:`_leak_windows`): ``tcond_ok_C`` = largest
       normal T_cond deviation + ``tcond_ok_margin_C`` (capped at ``tcond_fault_C``), then
       ``k_leak`` = largest normal leak statistic among windows inside that T_cond band +
       ``k_leak_margin`` (both margins ASSUMPTIONS).

    The profile is learned from the campaign's normal runs; the calibration runs are separate
    from the held-out and test blocks.
    """
    normal = _tables(normal_block(twin, features, ecfg.n_normal, ecfg.normal_seed, ecfg.normal_h)[0], base)
    calib = _tables(normal_block(twin, features, ecfg.n_calib, ecfg.calib_seed, ecfg.calib_h)[0], base)
    cfg, rows, uncal = base, [], []
    for param, rule, candidates in ecfg.calibration:
        for value in candidates:
            n = _episodes_of(calib, normal, replace(cfg, **{param: value}), rule)
            rows.append(dict(param=param, value=value, rule=rule, episodes=n, kept=n == 0, method="grid"))
            if n == 0:
                break
        else:
            warnings.warn(f"{param}: every candidate gives {rule} episodes on the calibration normal runs")
            rows[-1]["kept"] = True
            uncal.append(param)
        cfg = replace(cfg, **{param: rows[-1]["value"]})
    win = _leak_windows(calib, normal, cfg)
    if len(win):
        tc_max = float(win.dtc.max())
        tc_ok = min(tc_max + ecfg.tcond_ok_margin_C, cfg.tcond_fault_C)
        z_max = float(win.z[win.dtc < tc_ok].max())
        cfg = replace(cfg, tcond_ok_C=round(tc_ok, 2), k_leak=round(z_max + ecfg.k_leak_margin, 2))
        n = _episodes_of(calib, normal, cfg, "refrigerant_leak")
        rows += [dict(param="tcond_ok_C", value=cfg.tcond_ok_C, rule="refrigerant_leak", episodes=n, kept=True,
                      method=f"normal max {tc_max:.2f} K + margin" + (" (capped)" if tc_ok < tc_max +
                                                                      ecfg.tcond_ok_margin_C else "")),
                 dict(param="k_leak", value=cfg.k_leak, rule="refrigerant_leak", episodes=n, kept=True,
                      method=f"normal max {z_max:.2f} sigma + margin")]
    else:
        uncal += ["tcond_ok_C", "k_leak"]
    return Calibration(cfg, pd.DataFrame(rows), tuple(uncal))


@lru_cache(maxsize=32)
def twin_calibration(twin: str = "v2", features: TwinFeatures = TwinFeatures(),
                     ecfg: EvaluationConfig = EVALUATION) -> Calibration:
    """Cached :func:`calibrate_detection`; the headline case (v2, all features, default
    calibration settings) returns the frozen :data:`DETECTION_TWIN` (a test checks it)."""
    if twin == "v2" and features == TwinFeatures() and ecfg.calibration_key() == EVALUATION.calibration_key():
        return Calibration(DETECTION_TWIN, pd.DataFrame(), ())
    return calibrate_detection(twin, features, ecfg=ecfg)


def twin_config(twin: str = "v2", features: TwinFeatures = TwinFeatures(),
                ecfg: EvaluationConfig = EVALUATION) -> DetectionConfig:
    """Detection thresholds of a twin variant, calibrated on its own NORMAL runs."""
    return twin_calibration(twin, features, ecfg).cfg


# =============== detection campaign ===============
def capacity_loss_at(raw: pd.DataFrame, t_h: float, faults: FaultParams = FAULTS) -> float:
    """Refrigerant-leak capacity loss (fraction of Qc) of a twin leak run at time ``t_h``.

    Twin truth read back from the unrounded run: the twins' leak model (``FaultParams.leak_per_h``
    per hour of compressor run time since the onset, capped at ``leak_max``) applied to the run's
    ``fault_active`` and true ``compressor_on`` columns.
    """
    t = raw.t_s.to_numpy(float)
    dt = float(np.median(np.diff(t)))
    on = (raw.fault_active.to_numpy() > 0) & (raw.compressor_on.to_numpy() > 0) & (t < t_h * 3600.0)
    return float(min(faults.leak_per_h * on.sum() * dt / 3600.0, faults.leak_max))


def _campaign(twin: str, features: TwinFeatures, n_seeds: int, onsets_h: Sequence[float],
              cfg: DetectionConfig, ecfg: EvaluationConfig, window_h: float | None = None,
              faults: Sequence[str] | None = None) -> tuple[pd.DataFrame, dict]:
    """Campaign rows plus per-run twin facts (normal kWh/day, true product time of the cuts)."""
    if len(onsets_h) > ecfg.max_onsets or n_seeds > ecfg.max_seeds:
        raise ValueError(f"at most {ecfg.max_onsets} onsets and {ecfg.max_seeds} seeds (fault seed block)")
    window_h = FAULTS.duration_h - FAULTS.onset_h if window_h is None else window_h
    names = detection.KNOWN_FAULTS if faults is None else [f for f in detection.KNOWN_FAULTS if f in faults]
    normal, kwh = normal_block(twin, features, ecfg.n_normal, ecfg.normal_seed, ecfg.normal_h)
    hold = normal_block(twin, features, ecfg.n_holdout, ecfg.holdout_seed, ecfg.holdout_h)[0]
    test = normal_block(twin, features, ecfg.n_test, ecfg.test_seed, ecfg.test_h)[0]
    extras = {"kwh_per_day": list(kwh), "prod_8C_min": []}
    hold_days, test_days = ecfg.n_holdout * ecfg.holdout_h / 24.0, ecfg.n_test * ecfg.test_h / 24.0
    rows, test_counts = [], None
    for k, onset in enumerate(onsets_h):
        hours = onset + window_h                                     # same time after the onset
        runs, leak_raw = {}, []
        for j, name in enumerate(detection.KNOWN_FAULTS):
            if name not in names:
                continue
            raw = simulate_runs(twin, name, n_seeds, ecfg.fault_seed + 1000 * k + 100 * j, features,
                                hours=hours, onset_h=onset)
            if name == "power_cut":
                extras["prod_8C_min"] += [safetime.true_safe_time(f, LIMITS.T_high, col="T_prod_true")
                                          for f in raw]
            if name == "refrigerant_leak":
                leak_raw = raw
            runs[name] = as_logged(raw)
        for i in range(n_seeds):
            faults = [(name, runs[name][i], onset) for name in names]
            res = detection.run_pipeline(list(normal), faults, list(hold), cfg, auto_duty=False)
            if test_counts is None:              # same profile and forest in every call
                prof = res["profile"]
                test_tab = [(d, prof.derive(c)) for d, c in _tables(test, cfg)]
                test_counts = detection.episode_counts(test_tab, prof, res["iforest"], res["cfg"])
            for name, s in res["summary"].iterrows():
                loss = (capacity_loss_at(leak_raw[i], onset + s.rule_delay_h)
                        if name == "refrigerant_leak" and s.rule_detected else np.nan)
                rows.append(dict(
                    fault=name, seed=i, onset_h=onset,
                    rule_detected=bool(s.rule_detected), rule_delay_h=s.rule_delay_h,
                    rule_false_before=int(s.false_alarms_before), other_rules_after=s.other_rules_after,
                    false_door_after=name != "door_open" and "door_open" in s.other_rules_after.split(","),
                    iforest_detected=bool(s.iforest_detected), iforest_delay_h=s.iforest_delay_h,
                    iforest_false_before=int(s.iforest_false_before),
                    holdout_rule_episodes=res["holdout"]["rule_episodes"],
                    holdout_if_episodes_insample=res["holdout"]["if_episodes"], holdout_days=hold_days,
                    test_rule_episodes=test_counts["rule_episodes"],
                    test_if_episodes=test_counts["if_episodes"], test_days=test_days,
                    pre_onset_days=onset / 24.0, window_h=window_h, leak_loss_at_detection=loss))
    df = pd.DataFrame(rows)
    df[["rule_delay_h", "iforest_delay_h"]] = df[["rule_delay_h", "iforest_delay_h"]].astype(float)
    return df, extras


def detection_campaign(n_seeds: int = 20, onsets_h: Sequence[float] = (12.0,),
                       cfg: DetectionConfig | None = None, twin: str = "v2",
                       features: TwinFeatures = TwinFeatures(),
                       ecfg: EvaluationConfig = EVALUATION, window_h: float | None = None,
                       faults: Sequence[str] | None = None) -> pd.DataFrame:
    """Monte-Carlo detection campaign on the twin, one row per (fault, seed, onset).

    The normal profile is learned from ``ecfg.n_normal`` normal runs (``normal_h`` h). The
    ``n_holdout`` held-out normal runs set the Isolation Forest threshold, so the forest's
    false alarms there are in-sample; the headline false alarms of both methods are counted on
    the fresh test block (``n_test`` x ``test_h`` h). Every fault run lasts until ``window_h``
    after its onset (None: ``FaultParams.duration_h - onset_h`` = 36 h). ``faults`` restricts
    the campaign to some faults (same seeds as the full campaign). Thresholds are fixed
    (``auto_duty`` off): ``cfg`` None uses :func:`twin_config`.

    Returns:
        Columns ``fault, seed, onset_h, rule_detected, rule_delay_h, rule_false_before,
        other_rules_after, false_door_after, iforest_detected, iforest_delay_h,
        iforest_false_before, holdout_rule_episodes, holdout_if_episodes_insample, holdout_days,
        test_rule_episodes, test_if_episodes, test_days, pre_onset_days, window_h,
        leak_loss_at_detection`` (twin capacity loss when the rules first flag a leak, NaN otherwise).
    """
    return _campaign(twin, features, n_seeds, onsets_h, cfg or twin_config(twin, features, ecfg), ecfg,
                     window_h, faults)[0]


def rate_upper_95(k: int, days: float) -> float:
    """One-sided 95 % Poisson upper bound of an alarm rate, per 7 days (0 alarms: about 3/days x 7)."""
    return float(0.5 * chi2.ppf(0.95, 2 * (k + 1)) / days * 7) if days > 0 else np.nan


def campaign_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Per fault and method (``rules``, ``iforest``): detection rate, median / P90 delay (h),
    false alarms per 7 days on the test block with its 95 % upper bound, on the held-out runs
    (rules; the forest's count there is in-sample and reported separately), before the onsets,
    and the cross-firing rate of the rules."""
    out = []
    for fault, g in df.groupby("fault", sort=False):
        for method, pre in (("rules", "rule"), ("iforest", "iforest")):
            delay = g[f"{pre}_delay_h"].dropna()
            k_test = int(g["test_rule_episodes" if method == "rules" else "test_if_episodes"].iloc[0])
            days = float(g.test_days.iloc[0])
            hold = g.holdout_rule_episodes if method == "rules" else g.holdout_if_episodes_insample
            hold_rate = float((hold / g.holdout_days).mean() * 7)
            out.append(dict(
                fault=fault, method=method, n_runs=len(g),
                detection_rate=float(g[f"{pre}_detected"].mean()),
                median_delay_h=float(delay.median()) if len(delay) else np.nan,
                p90_delay_h=float(delay.quantile(0.9)) if len(delay) else np.nan,
                false_per_7d_test=k_test / days * 7 if days > 0 else np.nan,
                false_per_7d_test_ub95=rate_upper_95(k_test, days),
                false_per_7d_holdout=hold_rate if method == "rules" else np.nan,
                false_per_7d_holdout_insample=hold_rate if method == "iforest" else np.nan,
                false_per_7d_pre_onset=float(g[f"{pre}_false_before"].sum() / g.pre_onset_days.sum() * 7),
                cross_fire_rate=float((g.other_rules_after != "-").mean()) if method == "rules" else np.nan,
                false_door_rate=float(g.false_door_after.mean()) if method == "rules" else np.nan))
    return pd.DataFrame(out).set_index(["fault", "method"])


# =============== safe time ===============
def history_tau(twin: str = "v2", features: TwinFeatures = TwinFeatures(),
                cfg: SafeTimeConfig = SafeTimeConfig(), ecfg: EvaluationConfig = EVALUATION,
                ambient: str = "probe") -> dict:
    """tau learned (:func:`coldroom.safetime.estimate_tau`) from a logged normal history of the twin."""
    raw = simulate_runs(twin, "normal", 1, ecfg.history_seed, features, hours=ecfg.history_h)[0]
    logged = as_logged([with_ambient(raw, ambient, ecfg.history_seed, twin, features, ecfg)])[0]
    return safetime.estimate_tau(safetime.load(logged, cfg), cfg)


def _at_cut(raw: pd.DataFrame) -> pd.Series:
    """Twin row at the first instant without mains power."""
    return raw.iloc[int(np.flatnonzero(raw.mains_ok.to_numpy() == 0)[0])]


def _air_key(t_lim: float) -> str:
    return f"air_{t_lim:g}C"


def _sweep_rows(twin: str, features: TwinFeatures, cases: Mapping[str, float], offsets_min: Sequence[int],
                cfg: SafeTimeConfig, ecfg: EvaluationConfig, limits: Sequence[float], ambient: str,
                seed_base: int, tau: dict) -> pd.DataFrame:
    """One row per (offset, case): forecasts on the logged cut and the twin truths."""
    if len(cases) > ecfg.max_cases or any(not 0 <= off < 1000 for off in offsets_min):
        raise ValueError(f"at most {ecfg.max_cases} cases and offsets in [0, 1000) min (seed blocks)")
    probe = probe_for(twin, features)
    rows = []
    for off in offsets_min:
        onset = ecfg.safetime_onset_h + off / 60.0
        for j, (name, m) in enumerate(cases.items()):
            seed = seed_base + 1000 * j + int(off)
            raw = simulate_runs(twin, "power_cut", 1, seed, features, pcm_kg=m, onset_h=onset,
                                cut_h=ecfg.safetime_cut_h, hours=onset + ecfg.safetime_cut_h)[0]
            df = safetime.load(as_logged([with_ambient(raw, ambient, seed, twin, features, ecfg)])[0], cfg)
            t_c, _, _ = safetime.find_cut(df, cfg)
            cut = _at_cut(raw)
            row = dict(case=name, pcm_kg=m, offset_min=off, seed=seed, ambient=ambient, tau_h=tau["tau"] / 3600,
                       T_air_at_cut=cut.T_room_true, T_prod_at_cut=cut.T_prod_true,
                       T_pcm_at_cut=cut.T_pcm, melt_frac_at_cut=cut.melt_frac)
            pf = product.product_forecast(df, t_c, m, tau, cfg, probe, limits)
            row.update(P0_C=pf["P0_C"], status=pf["status"])
            for lim in limits:
                a, p = _air_key(lim), product.key(lim)
                row[f"{a}_Mc_min"] = safetime.forecast(df, t_c, m, tau, replace(cfg, t_lim=lim))["Mc_min"]
                row[f"{a}_true_min"] = safetime.true_safe_time(raw, lim)
                for s in product.BAND_SUFFIXES:
                    row[f"{p}{s}_min"] = pf[f"{p}{s}_min"]
                truth = safetime.true_safe_time(raw, lim, col="T_prod_true")
                row[f"{p}_true_min"] = truth
                row[f"{p}_in_param_band"] = bool(pf[f"{p}_param_lo_min"] <= truth <= pf[f"{p}_param_hi_min"])
            rows.append(row)
    return pd.DataFrame(rows)


def fit_margins(sw: pd.DataFrame, cfg: SafeTimeConfig = SafeTimeConfig(), limits: Sequence[float] = EVAL_LIMITS,
                coverage: float = EVALUATION.margin_coverage) -> pd.DataFrame:
    """Empirical margins of the product forecast per (case, limit) from a sweep of SEPARATE cuts.

    With errors ``e = forecast - truth`` (valid cuts, finite forecast), ``margin_lo`` is the
    ``(1 + coverage) / 2`` quantile of ``e`` and ``margin_hi`` that of ``-e``, both floored at 0,
    so the band ``[forecast - margin_lo, forecast + margin_hi]`` never excludes the forecast.
    """
    q = (1 + coverage) / 2
    rows = []
    for name in sw.case.unique():
        g = sw[sw.case == name]
        for lim in limits:
            p = product.key(lim)
            v = g[(g[f"{p}_true_min"] >= cfg.window_min) & np.isfinite(g[f"{p}_min"])]
            e = v[f"{p}_min"] - v[f"{p}_true_min"]
            rows.append(dict(case=name, limit_C=lim, n_fit=len(e),
                             margin_lo_min=max(float(e.quantile(q)), 0.0) if len(e) else np.nan,
                             margin_hi_min=max(float((-e).quantile(q)), 0.0) if len(e) else np.nan))
    return pd.DataFrame(rows).set_index(["case", "limit_C"])


def safetime_on_twin(offsets_min: Sequence[int] = range(0, 80, 5), twin: str = "v2",
                     features: TwinFeatures = TwinFeatures(), cases: Mapping[str, float] | None = None,
                     cfg: SafeTimeConfig = SafeTimeConfig(), ecfg: EvaluationConfig = EVALUATION,
                     limits: Sequence[float] = EVAL_LIMITS, ambient: str = "probe",
                     margins: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Safe-time sweep over cut-start offsets: air (legacy Mc) and product forecasts vs the twin truth.

    Cut at ``safetime_onset_h + offset`` lasting ``safetime_cut_h`` (``cases``: name -> kg of ice,
    default ``PCM.cases``), seeds from the ``safetime_seed`` block. tau comes from
    :func:`history_tau`. Forecasts use the logged recording (the live API reads only the first
    ``window_min`` of the cut); truths use the unrounded twin (``T_room_true`` / ``T_prod_true``).
    The empirical margins are fitted (:func:`fit_margins`) on the same offsets and cases but on
    the separate ``margin_seed`` cuts, unless ``margins`` is given.

    Returns:
        ``(sweep, stats)``. Sweep: one row per (offset, case) with the PCM state at the cut and,
        per limit L, ``air_<L>C_Mc_min``, ``air_<L>C_true_min``, ``prod_<L>C_min``,
        ``prod_<L>C_param_lo_min`` / ``_param_hi_min`` (parameter uncertainty only),
        ``prod_<L>C_lo_min`` / ``_hi_min`` (empirical band: forecast -/+ margins), ``prod_<L>C_true_min``,
        ``prod_<L>C_in_param_band``, ``prod_<L>C_in_band`` (empirical). Stats: :func:`safetime_stats`.
    """
    cases = PCM.cases if cases is None else cases
    tau = history_tau(twin, features, cfg, ecfg, ambient)
    sw = _sweep_rows(twin, features, cases, offsets_min, cfg, ecfg, limits, ambient, ecfg.safetime_seed, tau)
    if margins is None:
        fit = _sweep_rows(twin, features, cases, offsets_min, cfg, ecfg, limits, ambient, ecfg.margin_seed, tau)
        margins = fit_margins(fit, cfg, limits, ecfg.margin_coverage)
    for i, row in sw.iterrows():
        m = margins_for(margins, row.case)
        for lim in limits:
            p = product.key(lim)
            sw.loc[i, [f"{p}_lo_min", f"{p}_hi_min"]] = product.empirical_band(row[f"{p}_min"], m.get(lim))
    for lim in limits:
        p = product.key(lim)
        sw[f"{p}_in_band"] = (sw[f"{p}_lo_min"] <= sw[f"{p}_true_min"]) & (sw[f"{p}_true_min"] <= sw[f"{p}_hi_min"])
    return sw, safetime_stats(sw, cfg, limits, margins)


def margins_for(margins: pd.DataFrame, case: str) -> dict[float, tuple[float, float]]:
    """``limit -> (margin_lo_min, margin_hi_min)`` of one case from :func:`fit_margins` (the
    ``margins`` argument of :func:`coldroom.product.product_forecast`); missing / NaN left out."""
    out = {}
    for (name, lim), r in margins.iterrows():
        if name == case and np.isfinite([r.margin_lo_min, r.margin_hi_min]).all():
            out[float(lim)] = (float(r.margin_lo_min), float(r.margin_hi_min))
    return out


def safetime_stats(sw: pd.DataFrame, cfg: SafeTimeConfig = SafeTimeConfig(),
                   limits: Sequence[float] = EVAL_LIMITS, margins: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per case, target (air Mc / product) and limit: :func:`coldroom.safetime.error_stats` vs the
    twin truth (minutes), plus the band coverages of the product forecast.

    As in :func:`coldroom.safetime.sweep_stats`, only cuts whose true time is at least
    ``window_min`` count; a limit not reached within the cut (true time NaN) is left out. Error =
    estimate - truth, positive = optimistic; an infinite estimate is optimistic (``n_inf``).
    """
    out = []
    for name in sw.case.unique():
        g = sw[sw.case == name]
        for lim in limits:
            a, p = _air_key(lim), product.key(lim)
            for target, est_col, true_col in (("air", f"{a}_Mc_min", f"{a}_true_min"),
                                              ("product", f"{p}_min", f"{p}_true_min")):
                v = g[g[true_col] >= cfg.window_min]
                st = safetime.error_stats(v[est_col] - v[true_col])
                row = dict(case=name, target=target, limit_C=lim, n_valid=st["n"], n_total=len(g),
                           bias_min=st["bias"], MAE_min=st["MAE"], P90_abs_min=st["P90"],
                           worst_optimistic_min=st["worst_optimistic"], pct_optimistic=st["pct_optimistic"],
                           n_inf=st["n_inf"], param_band_coverage=np.nan, emp_band_coverage=np.nan,
                           margin_lo_min=np.nan, margin_hi_min=np.nan)
                if target == "product" and len(v):
                    row["param_band_coverage"] = float(v[f"{p}_in_param_band"].mean())
                    if f"{p}_in_band" in v:
                        row["emp_band_coverage"] = float(v[f"{p}_in_band"].mean())
                    if margins is not None and (name, lim) in margins.index:
                        row["margin_lo_min"] = margins.loc[(name, lim), "margin_lo_min"]
                        row["margin_hi_min"] = margins.loc[(name, lim), "margin_hi_min"]
                out.append(row)
    return pd.DataFrame(out).set_index(["case", "target", "limit_C"])


def pcm_gain_table(sw: pd.DataFrame, t_lim: float = LIMITS.T_high) -> pd.DataFrame:
    """Headline PCM gain on the food: true product time to ``t_lim`` per case over the sweep's
    cut offsets (mean, sd, min, max, n) and the mean gain over the first case (no PCM)."""
    col = f"{product.key(t_lim)}_true_min"
    t = sw.groupby("case", sort=False)[col].agg(["mean", "std", "min", "max", "count"])
    t.columns = [f"{c}_min" if c != "count" else "n" for c in t.columns]
    t["gain_mean_min"] = t["mean_min"] - t["mean_min"].iloc[0]
    return t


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
              cfg: SafeTimeConfig = SafeTimeConfig(), ecfg: EvaluationConfig = EVALUATION,
              ambient: str = "probe") -> pd.DataFrame:
    """PCM cases of legacy step 3 (``PCM.cases``, 24 h, 4 h cut at 12 h, one seed) on the twin.

    Kept for legacy parity; the headline PCM gain is :func:`pcm_gain_table` over the sweep.
    :func:`cut_metrics` per case, plus the legacy air forecast ``Mc_8C_min`` (live API, logged
    data) and its error vs the true air time. Mc assumes fully frozen ice at the cut, so it is
    optimistic when the ice is already partly melted; ``mc_note`` flags those cases.
    """
    tau = history_tau(twin, features, cfg, ecfg, ambient)
    rows = []
    for name, m in PCM.cases.items():
        raw = simulate_runs(twin, "power_cut", 1, ecfg.pcm_seed, features, pcm_kg=m,
                            hours=PCM.duration_h, onset_h=PCM.onset_h, cut_h=PCM.cut_h)[0]
        row = cut_metrics(raw, name, m)
        df = safetime.load(as_logged([with_ambient(raw, ambient, ecfg.pcm_seed, twin, features, ecfg)])[0], cfg)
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
    (:func:`twin_calibration`, as a commissioning on normal data would do) unless ``cfg`` is
    given. Columns: rule and Isolation Forest detection rates over the four faults; rule false
    alarms per 7 days on the fresh test block and their 95 % upper bound; kWh/day of the
    normal runs; true product time to 8 degC of the campaign's power cuts (3 h, no PCM; mean over
    the cuts that reach it, ``product_8C_censored`` = cuts that do not); ``uncalibrated_params``
    (footnote: thresholds that normal data could not set; the row's false alarms then reflect
    the last grid value, see :func:`calibrate_detection`).
    """
    rows = []
    for name in variants or ablation_variants():
        twin, feats = _variant(name)
        cal = Calibration(cfg, pd.DataFrame(), ()) if cfg is not None else twin_calibration(twin, feats, ecfg)
        df, extras = _campaign(twin, feats, n_seeds, (FAULTS.onset_h,), cal.cfg, ecfg)
        prod = np.array(extras["prod_8C_min"], dtype=float)
        k, days = int(df.test_rule_episodes.iloc[0]), float(df.test_days.iloc[0])
        rows.append(dict(
            variant=name,
            rule_detection_rate=float(df.rule_detected.mean()),
            iforest_detection_rate=float(df.iforest_detected.mean()),
            rule_false_per_7d_test=k / days * 7,
            rule_false_per_7d_test_ub95=rate_upper_95(k, days),
            kwh_per_day_normal=float(np.mean(extras["kwh_per_day"])),
            product_safe_time_8C_min=float(np.nanmean(prod)) if np.isfinite(prod).any() else np.nan,
            product_8C_censored=int(np.isnan(prod).sum()),
            uncalibrated_params=",".join(cal.uncalibrated) or "-"))
    return pd.DataFrame(rows).set_index("variant")
