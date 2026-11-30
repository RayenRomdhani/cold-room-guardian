"""Unified evaluation on the digital twin: detection campaign, safe time (air and product), PCM, ablation."""
from __future__ import annotations

import math
from dataclasses import fields, replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from coldroom import evaluation, product, safetime
from coldroom.config import DETECTION_TWIN, EVALUATION, FAULTS, LIMITS, SafeTimeConfig, TwinFeatures
from coldroom.detection import KNOWN_FAULTS

REF_STEP3 = Path(__file__).resolve().parent / "reference" / "step3_summary.csv"
#: Campaign settings of the tests: headline calibration, short test block (scripts use 70 days).
CAMPAIGN = replace(EVALUATION, n_test=1, test_h=48.0)
#: Small sizes for the ablation test.
SMALL = replace(EVALUATION, n_normal=3, n_holdout=1, n_calib=1, n_test=1, test_h=48.0)
#: Smaller blocks for the slower (per-run) v1 twin.
SMALL_V1 = replace(CAMPAIGN, n_normal=3, n_holdout=1, n_calib=1)
#: Measured v2 leak detection rate of the 3-seed campaign (see test_every_fault_detected_by_rules).
V2_LEAK_RATE_3_SEEDS = 2 / 3
KEY8 = product.key(LIMITS.T_high)


@pytest.fixture(scope="module")
def campaign() -> pd.DataFrame:
    """Headline twin (v2) detection campaign with 3 seeds."""
    return evaluation.detection_campaign(n_seeds=3, ecfg=CAMPAIGN)


def test_every_fault_detected_by_rules(campaign: pd.DataFrame) -> None:
    """Every fault is detected by the rules, except one of the three v2 leaks (pinned).

    The missed leak (seed 0) reaches a leak statistic min(duty z, pull-down z) of 1.13 robust
    sigma within 36 h of onset (22.6 % capacity loss), below k_leak = 1.24 = largest normal value
    (0.74) + 0.5 margin. The leak is then still inside the normal summer variability; this is a
    measured limit of the twin, not tuned on fault data (docs/changes.md, Task 7 fix round 1).
    """
    assert len(campaign) == 3 * len(KNOWN_FAULTS)
    rules = evaluation.campaign_summary(campaign).xs("rules", level="method")
    assert set(rules.index) == set(KNOWN_FAULTS)
    others = [f for f in KNOWN_FAULTS if f != "refrigerant_leak"]
    assert (rules.loc[others, "detection_rate"] == 1.0).all(), rules
    assert rules.loc["refrigerant_leak", "detection_rate"] == pytest.approx(V2_LEAK_RATE_3_SEEDS)
    assert rules.median_delay_h.notna().all()


def test_zero_rule_false_alarms_with_upper_bound(campaign: pd.DataFrame) -> None:
    assert (campaign.holdout_rule_episodes == 0).all()
    assert (campaign.test_rule_episodes == 0).all()
    s = evaluation.campaign_summary(campaign)
    rules = s.xs("rules", level="method")
    assert (rules.false_per_7d_test == 0).all() and (rules.false_per_7d_holdout == 0).all()
    days = CAMPAIGN.n_test * CAMPAIGN.test_h / 24
    assert rules.false_per_7d_test_ub95.iloc[0] == pytest.approx(3.0 / days * 7, rel=0.01)   # rule of three
    forest = s.xs("iforest", level="method")
    assert forest.false_per_7d_holdout.isna().all()                  # in-sample: reported separately
    assert forest.false_per_7d_holdout_insample.notna().all()


def test_door_contact_removes_false_door_alarms(campaign: pd.DataFrame) -> None:
    drift = campaign[campaign.fault.isin(["fouled_condenser", "refrigerant_leak"])]
    assert not drift.false_door_after.any()


def test_campaign_v1_every_fault_detected() -> None:
    """The team's v1 twin with thresholds calibrated on its own normal runs: every fault caught."""
    df = evaluation.detection_campaign(n_seeds=1, twin="v1", ecfg=SMALL_V1)
    assert set(df.fault) == set(KNOWN_FAULTS)
    assert df.rule_detected.all()


def test_twin_config_is_reproduced_by_calibration() -> None:
    cal = evaluation.calibrate_detection(twin="v2")
    for name in EVALUATION.calibration_order():
        assert getattr(cal.cfg, name) == getattr(DETECTION_TWIN, name), (name, cal.log)
    assert cal.uncalibrated == ()
    assert DETECTION_TWIN.door_contact_gates_cycle_rule and DETECTION_TWIN.mains_gates_cut_rule
    assert {"param", "value", "rule", "episodes", "method"} <= set(cal.log.columns)


def test_seed_blocks_disjoint() -> None:
    blocks = EVALUATION.seed_blocks()
    seeds = [s for r in blocks.values() for s in r]
    assert len(seeds) == len(set(seeds))
    with pytest.raises(ValueError, match="overlap"):
        replace(EVALUATION, holdout_seed=EVALUATION.normal_seed + 1)
    with pytest.raises(ValueError, match="onsets"):
        evaluation.detection_campaign(n_seeds=1, onsets_h=(10.0, 12.0, 14.0), cfg=DETECTION_TWIN)


def test_pcm_gain_positive() -> None:
    t = evaluation.pcm_table().set_index("case")
    air = t.safe_time_8C_min
    assert air.pcm_6kg > air.pcm_3kg > air.no_pcm
    prod = t.product_safe_time_8C_min
    assert prod.pcm_6kg > prod.pcm_3kg > prod.no_pcm
    assert np.isfinite(t.loc[["pcm_3kg", "pcm_6kg"], ["T_pcm_at_cut", "melt_frac_at_cut"]].to_numpy()).all()
    assert {"Mc_8C_min", "Mc_8C_err_min", "mc_note"} <= set(t.columns)


def test_pcm_table_reports_partly_melted_ice_on_v1() -> None:
    t = evaluation.pcm_table(twin="v1").set_index("case")
    ref = pd.read_csv(REF_STEP3, index_col="case")                     # legacy step 3, rounded to 0.01
    for col in ref.columns:
        assert np.allclose(t.loc[ref.index, col].astype(float), ref[col], atol=0.01, equal_nan=True), col
    assert t.loc["pcm_6kg", "melt_frac_at_cut"] == pytest.approx(0.116, abs=0.01)
    assert t.loc["pcm_6kg", "Mc_8C_err_min"] > 0           # optimistic: ice not fully frozen at the cut
    assert "melted" in t.loc["pcm_6kg", "mc_note"]


def test_product_estimate_is_first_order_lag() -> None:
    t = np.arange(0.0, 20000.0, 10.0)
    air = np.where(t > 0, 1.0, 0.0)
    got = product.product_estimate(t, air, 3600.0, T0=0.0)
    assert got[-1] == pytest.approx(1 - math.exp(-t[-1] / 3600.0), abs=1e-9)
    assert np.allclose(product.product_estimate(t, air, 0.0), air)       # no lag: product = air


def test_error_stats_counts_infinite_forecast_as_optimistic() -> None:
    st = safetime.error_stats(pd.Series([-2.0, 4.0, np.inf, np.nan]))
    assert st["n"] == 3 and st["n_inf"] == 1
    assert st["pct_optimistic"] == pytest.approx(200 / 3)
    assert st["bias"] == pytest.approx(1.0) and st["worst_optimistic"] == pytest.approx(4.0)


@pytest.fixture(scope="module")
def v2_cut() -> dict:
    """v2 twin, 3 h cut without PCM, tau from a normal v2 history; logged with the ambient probe."""
    cfg = SafeTimeConfig()
    tau = evaluation.history_tau("v2", TwinFeatures(), cfg)
    seed = EVALUATION.safetime_seed
    raw = evaluation.simulate_runs("v2", "power_cut", 1, seed=seed)[0]
    logged = evaluation.as_logged([evaluation.with_ambient(raw, "probe", seed)])[0]
    return dict(cfg=cfg, tau=tau, raw=raw, logged=logged, t_cut=float(raw.t_s[raw.mains_ok == 0].iloc[0]))


def test_product_forecast_finite_and_conservative_band(v2_cut: dict, sweep: tuple) -> None:
    cfg, logged, t_cut = v2_cut["cfg"], v2_cut["logged"], v2_cut["t_cut"]
    live = safetime.load(logged[logged.t_s <= t_cut + 600.0], cfg)     # 10 min after the cut
    got = product.product_forecast(live, t_cut - 10.0, 0.0, v2_cut["tau"], cfg)
    assert got["status"] == "ok"
    est = got[f"{KEY8}_min"]
    assert np.isfinite([est, got[f"{KEY8}_param_lo_min"], got[f"{KEY8}_param_hi_min"]]).all()
    assert got[f"{KEY8}_param_lo_min"] <= est <= got[f"{KEY8}_param_hi_min"]
    assert math.isnan(got[f"{KEY8}_lo_min"]) and math.isnan(got[f"{KEY8}_hi_min"])   # no margins given
    with_m = product.product_forecast(live, t_cut - 10.0, 0.0, v2_cut["tau"], cfg, margins={LIMITS.T_high: (5.0, 2.0)})
    assert with_m[f"{KEY8}_lo_min"] == pytest.approx(est - 5.0) and with_m[f"{KEY8}_hi_min"] == pytest.approx(est + 2.0)
    for _, row in sweep[0].iterrows():                                         # every band miss is reported
        truth = row[f"{KEY8}_true_min"]
        assert bool(row[f"{KEY8}_in_band"]) == (row[f"{KEY8}_lo_min"] <= truth <= row[f"{KEY8}_hi_min"])
        assert row[f"{KEY8}_lo_min"] <= row[f"{KEY8}_min"] <= row[f"{KEY8}_hi_min"]


def test_product_forecast_never_raises(v2_cut: dict) -> None:
    cfg, logged, t_cut = v2_cut["cfg"], v2_cut["logged"], v2_cut["t_cut"]
    short = safetime.load(logged[logged.t_s <= t_cut + 10.0], cfg)
    got = product.product_forecast(short, t_cut, 0.0, v2_cut["tau"], cfg)
    assert got["status"] == "insufficient_data"
    assert math.isnan(got[f"{KEY8}_min"]) and math.isnan(got[f"{KEY8}_lo_min"])
    assert product.product_forecast(short, t_cut, 0.0, None, cfg)["status"] == "no_tau"


@pytest.fixture(scope="module")
def sweep() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Small headline safe-time sweep (all PCM cases, 2 offsets) with its empirical margins."""
    return evaluation.safetime_on_twin(offsets_min=(0, 30))


def test_safetime_on_twin_air_and_product(sweep: tuple[pd.DataFrame, pd.DataFrame]) -> None:
    sw, stats = sweep
    assert len(sw) == 6 and (sw.ambient == "probe").all()
    assert {"T_pcm_at_cut", "melt_frac_at_cut", f"{KEY8}_in_param_band", f"{KEY8}_in_band"} <= set(sw.columns)
    assert set(stats.index.get_level_values("target")) == {"air", "product"}
    assert set(stats.index.get_level_values("limit_C")) == {LIMITS.T_high, LIMITS.T_low}
    assert {"n_valid", "bias_min", "MAE_min", "pct_optimistic", "n_inf", "param_band_coverage",
            "emp_band_coverage", "margin_lo_min", "margin_hi_min"} <= set(stats.columns)
    prod8 = stats.xs(("product", LIMITS.T_high), level=("target", "limit_C"))
    assert (prod8.n_valid > 0).all() and prod8.bias_min.notna().all() and prod8.emp_band_coverage.notna().all()


def test_pcm_gain_from_sweep(sweep: tuple[pd.DataFrame, pd.DataFrame]) -> None:
    gain = evaluation.pcm_gain_table(sweep[0])
    assert list(gain.index) == list(evaluation.PCM.cases)
    assert gain.mean_min.pcm_6kg > gain.mean_min.pcm_3kg > gain.mean_min.no_pcm
    assert gain.gain_mean_min.no_pcm == 0 and (gain.n == 2).all()


def test_ambient_fallback_row(sweep: tuple) -> None:
    margins = sweep[1].xs("product", level="target")[["margin_lo_min", "margin_hi_min"]]
    sw, _ = evaluation.safetime_on_twin(offsets_min=(0,), cases={"no_pcm": 0.0}, ambient="fallback", margins=margins)
    assert (sw.ambient == "fallback").all() and np.isfinite(sw[f"{KEY8}_min"]).all()


def test_ablation_table_shape() -> None:
    names = evaluation.ablation_variants()
    assert names[:2] == ["v2", "v1"] and len(names) == 2 + len(fields(TwinFeatures))
    pick = [names[2]]                       # one row (runtime); v1: test_campaign_v1_every_fault_detected
    t = evaluation.ablation_table(n_seeds=1, variants=pick, ecfg=SMALL)
    assert list(t.index) == pick
    assert {"rule_detection_rate", "rule_false_per_7d_test", "rule_false_per_7d_test_ub95", "kwh_per_day_normal",
            "product_safe_time_8C_min", "uncalibrated_params"} <= set(t.columns)
    assert np.isfinite(t.kwh_per_day_normal).all() and (t.kwh_per_day_normal > 0).all()


def test_capacity_loss_at_follows_the_leak_model() -> None:
    """Loss = leak_per_h x compressor hours since onset, capped at leak_max (twin truth)."""
    t = np.arange(0.0, 20 * 3600.0, 10.0)
    raw = pd.DataFrame({"t_s": t, "fault_active": (t >= 3600.0).astype(int), "compressor_on": 1})
    assert evaluation.capacity_loss_at(raw, 0.5) == 0.0
    assert evaluation.capacity_loss_at(raw, 11.0) == pytest.approx(FAULTS.leak_per_h * 10.0)
    capped = raw.assign(t_s=raw.t_s * 10)                       # 190 h of run time: capped
    assert evaluation.capacity_loss_at(capped, 200.0) == pytest.approx(FAULTS.leak_max)


def test_campaign_window_and_fault_subset() -> None:
    """A leak-only campaign with a longer window: window recorded, capacity loss at detection."""
    df = evaluation.detection_campaign(n_seeds=1, ecfg=CAMPAIGN, window_h=48.0, faults=["refrigerant_leak"])
    assert set(df.fault) == {"refrigerant_leak"} and (df.window_h == 48.0).all()
    loss = df.leak_loss_at_detection
    assert (loss.isna() == ~df.rule_detected).all()
    assert ((loss.dropna() > 0) & (loss.dropna() <= FAULTS.leak_max)).all()
