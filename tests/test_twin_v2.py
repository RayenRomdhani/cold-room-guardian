"""Improved digital twin (v2): v1 parity, two-node physics, COP power, ambient, batching."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from coldroom import twin, twin_v2
from coldroom.config import COMMON_COLUMNS, LIMITS, ROOM, V2_PARAMS, TwinFeatures

HOURS = 24.0


def _runs(comp: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Durations (s) and states of the complete ON/OFF runs (first and last dropped)."""
    edges = np.r_[0, np.flatnonzero(np.diff(comp)) + 1, len(comp)]
    return (np.diff(edges) * ROOM.dt)[1:-1], comp[edges[:-1]][1:-1]


def _first_above(df: pd.DataFrame, col: str, limit: float, t0: float) -> float:
    """First time (s) at or after ``t0`` where ``col`` exceeds ``limit``."""
    after = df[(df["t_s"] > t0) & (df[col] > limit)]
    return float(after["t_s"].iloc[0])


@pytest.mark.parametrize("scenario", ["normal", "power_cut"])
def test_v1_features_match_twin_v1_physics(scenario: str) -> None:
    v1 = twin.simulate(scenario, hours=HOURS)
    v2 = twin_v2.simulate(scenario, hours=HOURS, features=TwinFeatures.v1(), noise=False)
    assert len(v1) == len(v2)
    np.testing.assert_allclose(v2["T_room_true"], v1["T_room_true"], rtol=0, atol=1e-9)
    np.testing.assert_array_equal(v2["compressor_on"], v1["compressor_on"])
    assert list(v2["event"]) == list(v1["event"])


def test_columns_common_first_plus_new() -> None:
    df = twin_v2.simulate("normal", hours=2)
    assert tuple(df.columns[:len(COMMON_COLUMNS)]) == COMMON_COLUMNS
    assert set(twin.COLUMNS) | {"T_prod_true", "P_el_W"} == set(df.columns)


def test_product_lags_air() -> None:
    df = twin_v2.simulate("power_cut", hours=HOURS)
    t0 = 12 * 3600
    assert (_first_above(df, "T_prod_true", LIMITS.T_low, t0)
            > _first_above(df, "T_room_true", LIMITS.T_low, t0))
    assert (_first_above(df, "T_prod_true", LIMITS.T_high, t0)
            > _first_above(df, "T_room_true", LIMITS.T_high, t0))


def test_fouling_raises_power() -> None:
    def energy_and_on_power(scenario: str) -> tuple[float, float]:
        df = twin_v2.simulate(scenario, hours=48)
        day2 = df[df["t_s"] > 24 * 3600]
        kwh = float(day2["P_el_W"].sum() * ROOM.dt / 3.6e6)
        return kwh, float(day2.loc[day2["compressor_on"] == 1, "P_el_W"].mean())

    kwh_n, p_n = energy_and_on_power("normal")
    kwh_f, p_f = energy_and_on_power("fouled_condenser")
    assert kwh_f > 1.10 * kwh_n
    assert p_f > p_n


def test_duty_rises_with_ambient() -> None:
    def duty(t_mean: float) -> float:
        p = replace(V2_PARAMS, T_out_mean=t_mean)
        return float(twin_v2.simulate("normal", hours=HOURS, params=p)["compressor_on"].mean())

    assert duty(32.0) > duty(28.7) > duty(22.0)


def test_batch_runs_independent() -> None:
    runs = twin_v2.simulate_batch("normal", n_runs=3, hours=2, seed=5)
    assert len(runs) == 3
    assert not np.allclose(runs[0]["T_room"], runs[1]["T_room"])
    np.testing.assert_array_equal(runs[0]["T_room_true"], runs[2]["T_room_true"])
    single = twin_v2.simulate("normal", hours=2, seed=6)
    pd.testing.assert_frame_equal(runs[1], single)


def test_quantised_measurements() -> None:
    df = twin_v2.simulate("normal", hours=2)
    steps = df["T_room"] / V2_PARAMS.ds18b20_step
    np.testing.assert_allclose(steps, np.round(steps), atol=1e-9)


def test_anti_short_cycle_and_defrost() -> None:
    df = twin_v2.simulate("normal", hours=HOURS)
    dur, st = _runs(df["compressor_on"].to_numpy())
    assert dur[st == 0].min() >= V2_PARAMS.min_off_s
    heater = (df["compressor_on"] == 0) & (df["P_el_W"] > 0)
    n_def = int((heater.astype(int).diff() == 1).sum())
    assert n_def == V2_PARAMS.defrost_per_day


def test_energy_balance_closes() -> None:
    p, dt = V2_PARAMS, ROOM.dt
    df = twin_v2.simulate("normal", hours=HOURS, noise=False)
    t_air = np.r_[ROOM.T_set, df["T_room_true"].to_numpy()]
    t_prod = np.r_[ROOM.T_set, df["T_prod_true"].to_numpy()]
    s = df["compressor_on"].to_numpy()
    heater = np.where((s == 0) & (df["P_el_W"].to_numpy() > 0),
                      p.defrost_W * p.defrost_air_frac, 0.0)
    gains = (ROOM.UA * (df["T_out"].to_numpy() - t_air[:-1]) + heater).sum() * dt
    q_cool = (s * ROOM.Qc).sum() * dt
    d_u = p.C_air * (t_air[-1] - t_air[0]) + p.C_prod * (t_prod[-1] - t_prod[0])
    assert gains == pytest.approx(q_cool + d_u, rel=0.01)
