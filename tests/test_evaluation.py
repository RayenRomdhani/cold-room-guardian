"""Unified evaluation on the digital twin: detection campaign, safe time (air and product), PCM, ablation."""
from __future__ import annotations

import math
from dataclasses import fields, replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from coldroom import evaluation, product, safetime
from coldroom.config import DETECTION_TWIN, EVALUATION, LIMITS, SafeTimeConfig, TwinFeatures
from coldroom.detection import KNOWN_FAULTS

REF_STEP3 = Path(__file__).resolve().parent / "reference" / "step3_summary.csv"
#: Small campaign sizes for the ablation test (headline sizes are run by scripts/run_all.py).
SMALL = replace(EVALUATION, n_normal=3, n_holdout=1, n_calib=1)


@pytest.fixture(scope="module")
def campaign() -> pd.DataFrame:
    """Headline twin (v2) detection campaign with 3 seeds."""
    return evaluation.detection_campaign(n_seeds=3)


def test_every_fault_detected_by_rules(campaign: pd.DataFrame) -> None:
    """All faults are caught on v2 except some leaks within 36 h (docs/changes.md, Task 7).

    On v2 (summer ambient, no ambient probe) the leak's long, weak pull-down cycles also match
    the door cycle rule; those cycles are masked as one-off events and the leak rule can miss
    the run. This is a finding of the twin, not tuned away on fault data.
    """
    assert len(campaign) == 3 * len(KNOWN_FAULTS)
    rules = evaluation.campaign_summary(campaign).xs("rules", level="method")
    assert set(rules.index) == set(KNOWN_FAULTS)
    others = [f for f in KNOWN_FAULTS if f != "refrigerant_leak"]
    assert (rules.loc[others, "detection_rate"] == 1.0).all(), rules
    assert rules.loc["refrigerant_leak", "detection_rate"] >= 0.5, rules
    assert rules.median_delay_h.notna().all()


def test_zero_rule_false_alarms_on_holdout(campaign: pd.DataFrame) -> None:
    assert (campaign.holdout_rule_episodes == 0).all()
    rules = evaluation.campaign_summary(campaign).xs("rules", level="method")
    assert (rules.false_per_7d_holdout == 0).all()


def test_campaign_v1_every_fault_detected() -> None:
    """The team's v1 twin with thresholds calibrated on its own normal runs: every fault caught."""
    df = evaluation.detection_campaign(n_seeds=1, twin="v1")
    assert set(df.fault) == set(KNOWN_FAULTS)
    assert df.rule_detected.all()


def test_twin_config_is_reproduced_by_calibration() -> None:
    cfg, log = evaluation.calibrate_detection(twin="v2")
    for name in EVALUATION.calibration_order():
        assert getattr(cfg, name) == getattr(DETECTION_TWIN, name), (name, log)
    assert {"param", "value", "rule", "episodes"} <= set(log.columns)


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


@pytest.fixture(scope="module")
def v2_cut() -> dict:
    """v2 twin, 3 h cut without PCM, tau from a normal v2 history; all via the CSV round trip."""
    cfg = SafeTimeConfig()
    tau = evaluation.history_tau("v2", TwinFeatures(), cfg)
    raw = evaluation.simulate_runs("v2", "power_cut", 1, seed=EVALUATION.safetime_seed)[0]
    return dict(cfg=cfg, tau=tau, raw=raw, t_cut=float(raw.t_s[raw.mains_ok == 0].iloc[0]))


def test_product_forecast_finite_and_conservative_band(v2_cut: dict) -> None:
    cfg, raw, t_cut = v2_cut["cfg"], v2_cut["raw"], v2_cut["t_cut"]
    live = safetime.load(raw[raw.t_s <= t_cut + 600.0], cfg)          # 10 min after the cut
    got = product.product_forecast(live, t_cut, 0.0, v2_cut["tau"], cfg)
    assert got["status"] == "ok"
    key = product.key(LIMITS.T_high)
    est, lo, hi = got[f"{key}_min"], got[f"{key}_lo_min"], got[f"{key}_hi_min"]
    assert np.isfinite([est, lo, hi]).all()
    assert lo <= est <= hi
    truth = safetime.true_safe_time(raw, LIMITS.T_high, col="T_prod_true")
    assert lo <= truth                                                  # the band is not optimistic
    row = evaluation.safetime_on_twin(offsets_min=(0,), cases={"no_pcm": 0.0})[0].iloc[0]
    assert bool(row[f"{key}_in_band"]) == (lo <= truth <= hi)          # a miss is reported


def test_product_forecast_never_raises(v2_cut: dict) -> None:
    cfg, raw, t_cut = v2_cut["cfg"], v2_cut["raw"], v2_cut["t_cut"]
    short = safetime.load(raw[raw.t_s <= t_cut + 10.0], cfg)
    got = product.product_forecast(short, t_cut, 0.0, v2_cut["tau"], cfg)
    assert got["status"] == "insufficient_data"
    assert math.isnan(got[f"{product.key(LIMITS.T_high)}_min"])
    assert product.product_forecast(short, t_cut, 0.0, None, cfg)["status"] == "no_tau"


def test_safetime_on_twin_air_and_product() -> None:
    sw, stats = evaluation.safetime_on_twin(offsets_min=(0, 30), cases={"no_pcm": 0.0, "pcm_3kg": 3.0})
    assert len(sw) == 4
    assert {"T_pcm_at_cut", "melt_frac_at_cut"} <= set(sw.columns)
    assert set(stats.index.get_level_values("target")) == {"air", "product"}
    assert set(stats.index.get_level_values("limit_C")) == {LIMITS.T_high, LIMITS.T_low}
    assert {"n_valid", "bias_min", "MAE_min", "pct_optimistic"} <= set(stats.columns)
    prod8 = stats.xs(("product", LIMITS.T_high), level=("target", "limit_C"))
    assert (prod8.n_valid > 0).all() and prod8.bias_min.notna().all()


def test_ablation_table_shape() -> None:
    names = evaluation.ablation_variants()
    assert names[:2] == ["v2", "v1"] and len(names) == 2 + len(fields(TwinFeatures))
    pick = ["v2", "v1", names[2]]
    t = evaluation.ablation_table(n_seeds=1, variants=pick, ecfg=SMALL)
    assert list(t.index) == pick
    assert {"rule_detection_rate", "rule_false_per_7d_holdout", "kwh_per_day_normal",
            "product_safe_time_8C_min"} <= set(t.columns)
    assert np.isfinite(t.kwh_per_day_normal).all() and (t.kwh_per_day_normal > 0).all()
