"""Regression of the ported step-5 safe-time estimation and checks of the live forecast API."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from coldroom import safetime
from coldroom.config import SafeTimeConfig
from coldroom.twin import simulate
from tests.legacy import safetime as legacy_st

REF = Path(__file__).resolve().parent / "reference" / "step5"
#: Legacy step-5 run used UA_pcm = 20/3 W/K/kg (step-3 model) and T_lim = 8 degC.
LEGACY_CFG = SafeTimeConfig(ua_pcm_kg=20.0 / 3, t_lim=8.0)
TOL_MIN = 0.05
#: Sweep of the legacy demo: cut start = 12 h + offset, 14 h cut, offsets 0..75 min every 5 min.
SWEEP_OFFSETS = range(0, 80, 5)
SWEEP_CUT_H = 14.0


def _legacy_sim(m_ice: float, offset_min: int) -> tuple[pd.DataFrame, float, float]:
    """Legacy demo simulator wrapped as a sweep simulator (same call as legacy ``run_sweep``)."""
    start_h = 12 + offset_min / 60
    raw, truth = legacy_st.simulate(start_h + SWEEP_CUT_H, cut_start_h=start_h, cut_dur_h=SWEEP_CUT_H,
                                    m_ice=m_ice, seed=1000 + offset_min + int(10 * m_ice),
                                    ua_pcm_kg=LEGACY_CFG.ua_pcm_kg)
    return raw.drop(columns=["T_room_true"]), start_h, truth


@pytest.fixture(scope="module")
def legacy_demo(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """Ported pipeline run on the legacy demo inputs (same calls as ``scripts/make_reference.py``)."""
    folder = tmp_path_factory.mktemp("step5")
    cases, truth, history = legacy_st.make_demo(str(folder / "input"), legacy_st.Config())
    tau_info = safetime.estimate_tau(safetime.load(history, LEGACY_CFG), LEGACY_CFG)
    rows = []
    for case in cases:
        df = safetime.load(case["path"], LEGACY_CFG)
        t_c, t_end, how = safetime.find_cut(df, LEGACY_CFG, case["start"])
        row = safetime.evaluate(df, t_c, t_end, case["pcm"], tau_info, LEGACY_CFG, truth[case["name"]])
        rows.append(dict(case=case["name"], cut_start_h=round(t_c / 3600, 3), cut_found=how,
                         cut_end_h=round(t_end / 3600, 2), **row))
    res = pd.DataFrame(rows).set_index("case")
    sw = safetime.sweep(_legacy_sim, legacy_st.SIM_CASES, SWEEP_OFFSETS, tau_info, LEGACY_CFG)
    return dict(tau=tau_info, results=res, sweep=sw, stats=safetime.sweep_stats(sw, LEGACY_CFG))


def _assert_frame_close(got: pd.DataFrame, ref: pd.DataFrame) -> None:
    assert list(got.index) == list(ref.index)
    assert list(got.columns) == list(ref.columns)
    for col in ref.columns:
        for idx in ref.index:
            a, b = got.loc[idx, col], ref.loc[idx, col]
            if isinstance(b, str):
                assert a == b, (idx, col)
            elif pd.isna(b):
                assert pd.isna(a), (idx, col)
            else:
                assert float(a) == pytest.approx(float(b), abs=TOL_MIN), (idx, col)


def test_reproduces_legacy_demo(legacy_demo: dict) -> None:
    ref_tau = json.loads((REF / "tau.json").read_text())
    for key, value in ref_tau.items():
        if isinstance(value, str):
            assert legacy_demo["tau"][key] == value, key
        else:
            assert float(legacy_demo["tau"][key]) == pytest.approx(value, rel=1e-6), key
    _assert_frame_close(legacy_demo["results"], pd.read_csv(REF / "safe_time_results.csv", index_col="case"))
    _assert_frame_close(legacy_demo["stats"], pd.read_csv(REF / "safe_time_sweep_summary.csv", index_col="case"))


@pytest.fixture(scope="module")
def twin_tau() -> dict:
    """tau learned from a normal twin recording without PCM (the room property)."""
    return safetime.estimate_tau(safetime.load(simulate("normal", seed=1), SafeTimeConfig()), SafeTimeConfig())


def test_pcm_increases_safe_time(twin_tau: dict) -> None:
    cfg = SafeTimeConfig()
    truths, forecasts = [], []
    for m in (0.0, 3.0, 6.0):
        raw = simulate("power_cut", pcm_kg=m, seed=1)
        truths.append(safetime.true_safe_time(raw, cfg.t_lim))
        df = safetime.load(raw, cfg)
        t_c, _, _ = safetime.find_cut(df, cfg)
        forecasts.append(safetime.forecast(df, t_c, m, twin_tau, cfg)["Mc_min"])
    assert all(math.isfinite(t) for t in truths)
    assert truths[0] < truths[1] < truths[2]
    assert forecasts[0] < forecasts[1] < forecasts[2]


def test_forecast_live_window_only(twin_tau: dict) -> None:
    cfg = SafeTimeConfig()
    raw = simulate("power_cut", pcm_kg=3.0, seed=1)
    t_cut = float(raw.t_s[raw.mains_ok == 0].iloc[0])
    live = safetime.load(raw[raw.t_s <= t_cut + 600.0], cfg)       # data up to 10 min after the cut
    t_c, _, _ = safetime.find_cut(live, cfg)
    got = safetime.forecast(live, t_c, 3.0, twin_tau, cfg)
    assert set(got) == {"M1_min", "M2_min", "M2_lo_min", "M2_hi_min", "M3_min", "Mc_min", "T0_C",
                        "hp_hat_W_per_K", "status"}
    assert got["status"] == "ok"
    assert np.isfinite(got["Mc_min"])
    assert got["Mc_min"] == min(got["M2_min"], got["M3_min"])
    assert got["M2_lo_min"] <= got["M2_min"] <= got["M2_hi_min"]
    full = safetime.load(raw, cfg)                                  # later data must not change it
    assert safetime.forecast(full, t_c, 3.0, twin_tau, cfg) == got


def _cut_start(raw: pd.DataFrame) -> float:
    """Time of the first twin row without mains power."""
    return float(raw.t_s[raw.mains_ok == 0].iloc[0])


def _all_nan(got: dict) -> bool:
    return all(math.isnan(got[k]) for k in safetime.FORECAST_KEYS)


@pytest.mark.parametrize("n_after", [1, 2])
def test_forecast_too_few_samples_returns_nan(twin_tau: dict, n_after: int) -> None:
    cfg = SafeTimeConfig()
    raw = simulate("power_cut", pcm_kg=3.0, seed=1)
    t_cut = _cut_start(raw)
    dt = float(raw.t_s.diff().median())
    live = safetime.load(raw[raw.t_s <= t_cut + (n_after - 1) * dt], cfg)
    assert int((live.t >= live.t.iloc[-1] - (n_after - 1) * dt).sum()) == n_after
    got = safetime.forecast(live, t_cut, 3.0, twin_tau, cfg)
    assert got["status"] == "insufficient_data" and _all_nan(got)


def test_forecast_cut_after_last_row_and_gap(twin_tau: dict) -> None:
    cfg = SafeTimeConfig()
    raw = simulate("power_cut", pcm_kg=3.0, seed=1)
    t_cut = _cut_start(raw)
    live = safetime.load(raw[raw.t_s <= t_cut + 600.0], cfg)
    late = safetime.forecast(live, float(live.t.iloc[-1]) + 60.0, 3.0, twin_tau, cfg)
    assert late["status"] == "insufficient_data" and _all_nan(late)
    gap = raw[(raw.t_s <= t_cut + 600.0) & ~raw.t_s.between(t_cut + 120.0, t_cut + 300.0)]
    got = safetime.forecast(safetime.load(gap, cfg), t_cut, 3.0, twin_tau, cfg)
    assert got["status"] == "insufficient_data" and _all_nan(got)


def test_forecast_power_back_inside_window(twin_tau: dict) -> None:
    cfg = SafeTimeConfig()
    raw = simulate("power_cut", pcm_kg=3.0, seed=1, cut_h=0.05)         # power back after 3 min
    t_cut = _cut_start(raw)
    t_back = float(raw.t_s[(raw.t_s > t_cut) & (raw.mains_ok == 1)].iloc[0])
    assert t_back - t_cut == pytest.approx(180.0)
    got = safetime.forecast(safetime.load(raw[raw.t_s <= t_cut + 600.0], cfg), t_cut, 3.0, twin_tau, cfg)
    before = safetime.forecast(safetime.load(raw[raw.t_s < t_back], cfg), t_cut, 3.0, twin_tau, cfg)
    assert got["status"] == "power_back" and before["status"] == "ok"
    assert {k: got[k] for k in safetime.FORECAST_KEYS} == {k: before[k] for k in safetime.FORECAST_KEYS}
    short = safetime.load(raw[raw.t_s <= t_cut + 600.0], cfg)
    short.loc[short.t >= short.t[short.power_ok == 0].iloc[0] + 30.0, "power_ok"] = 1   # back after 30 s
    got = safetime.forecast(short, t_cut, 3.0, twin_tau, cfg)
    assert got["status"] == "power_back" and _all_nan(got)


def test_forecast_without_cycle_tau(twin_tau: dict) -> None:
    cfg = SafeTimeConfig()
    past = simulate("power_cut", pcm_kg=0.0, seed=2)
    no_cycles = safetime.load(past[past.t_s >= _cut_start(past) - 60.0], cfg)   # no cycle before the cut
    tau_cut = safetime.estimate_tau(no_cycles, cfg)
    assert tau_cut["source"] == "cut" and math.isnan(tau_cut["tau_cycles"])
    raw = simulate("power_cut", pcm_kg=3.0, seed=1)
    t_cut = _cut_start(raw)
    live = safetime.load(raw[raw.t_s <= t_cut + 600.0], cfg)
    got = safetime.forecast(live, t_cut, 3.0, tau_cut, cfg)
    assert got["status"] == "ok" and np.isfinite([got["Mc_min"], got["M2_lo_min"], got["M2_hi_min"]]).all()
    no_se = safetime.forecast(live, t_cut, 3.0, {"tau": twin_tau["tau"], "se": np.nan}, cfg)
    assert np.isfinite(no_se["Mc_min"]) and math.isnan(no_se["M2_lo_min"]) and math.isnan(no_se["M2_hi_min"])
    none = safetime.forecast(live, t_cut, 3.0, None, cfg)
    assert none["status"] == "no_tau" and _all_nan(none)


def test_true_safe_time_censored() -> None:
    raw = simulate("power_cut", pcm_kg=0.0, seed=1)
    assert math.isnan(safetime.true_safe_time(raw, 40.0))
    assert math.isnan(safetime.true_safe_time(simulate("normal", seed=1), 8.0))   # no cut at all
