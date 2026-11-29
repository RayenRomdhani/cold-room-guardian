"""Improved digital twin (v2): v1 parity, two-node physics, COP power, ambient, batching."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from coldroom import twin, twin_v2
from coldroom.config import COMMON_COLUMNS, FAULTS, LIMITS, PCM, ROOM, V2_PARAMS, TwinFeatures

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


def _day2_energy_and_on_power(scenario: str) -> tuple[float, float]:
    """kWh and mean P_el while ON over day 2 of a 48 h run (same seed, same ambient)."""
    df = twin_v2.simulate(scenario, hours=48)
    day2 = df[df["t_s"] > 24 * 3600]
    kwh = float(day2["P_el_W"].sum() * ROOM.dt / 3.6e6)
    return kwh, float(day2.loc[day2["compressor_on"] == 1, "P_el_W"].mean())


def test_fouling_raises_power() -> None:
    kwh_n, p_n = _day2_energy_and_on_power("normal")
    kwh_f, p_f = _day2_energy_and_on_power("fouled_condenser")
    assert kwh_f > 1.10 * kwh_n
    assert p_f > p_n
    assert p_f > 1.05 * p_n


def test_leak_power_nearly_unchanged() -> None:
    _, p_n = _day2_energy_and_on_power("normal")
    _, p_l = _day2_energy_and_on_power("refrigerant_leak")
    assert p_l == pytest.approx(p_n, rel=0.05)


def test_duty_rises_with_ambient() -> None:
    def duty(t_mean: float) -> float:
        p = replace(V2_PARAMS, T_out_mean=t_mean)
        return float(twin_v2.simulate("normal", hours=HOURS, params=p)["compressor_on"].mean())

    assert duty(32.0) > duty(28.7) > duty(22.0)


def test_batch_runs_independent() -> None:
    runs = twin_v2.simulate_batch("normal", n_runs=3, hours=2, seed=5)
    assert len(runs) == 3
    assert not np.allclose(runs[0]["T_room"], runs[1]["T_room"])
    assert not np.allclose(runs[0]["T_room_true"], runs[1]["T_room_true"])   # run variability
    assert runs[0]["T_out"].iloc[0] != runs[1]["T_out"].iloc[0]
    pd.testing.assert_frame_equal(runs[0], twin_v2.simulate("normal", hours=2, seed=5))
    # no stream overlap between neighbouring seeds (run 1 of seed 1 vs run 0 of seed 2)
    a = twin_v2.simulate_batch("normal", n_runs=2, hours=2, seed=1)[1]
    b = twin_v2.simulate("normal", hours=2, seed=2)
    assert not np.allclose(a["T_room_true"], b["T_room_true"])
    assert not np.allclose(a["current_A"], b["current_A"])


def test_run_variability_off_gives_identical_physics() -> None:
    feats = replace(TwinFeatures(), run_variability=False)
    runs = twin_v2.simulate_batch("normal", n_runs=2, hours=2, features=feats)
    np.testing.assert_array_equal(runs[0]["T_room_true"], runs[1]["T_room_true"])
    assert not np.allclose(runs[0]["T_room"], runs[1]["T_room"])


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


def _pcm_enthalpy(t_pcm: float, frac: float, m: float) -> float:
    """Inverse of :func:`coldroom.twin.pcm_state`."""
    if frac <= 0.0:
        return m * PCM.c_ice * t_pcm
    if frac >= 1.0:
        return m * PCM.Lf + m * PCM.c_water * t_pcm
    return frac * m * PCM.Lf


@pytest.mark.parametrize("scenario,pcm_kg", [("normal", 0.0), ("door_open", 0.0),
                                             ("fouled_condenser", 0.0), ("power_cut", 6.0)])
def test_energy_balance_closes(scenario: str, pcm_kg: float) -> None:
    """Gains through walls, door and heater = heat removed by the evaporator + stored energy."""
    p, dt = V2_PARAMS, ROOM.dt
    feats = replace(TwinFeatures(), run_variability=False)
    df = twin_v2.simulate(scenario, pcm_kg=pcm_kg, hours=HOURS, features=feats, noise=False)
    n = len(df) - 1          # steps 0..n-1; the last row holds the PCM state at the start of step n
    t_air = np.r_[ROOM.T_set, df["T_room_true"].to_numpy()]
    t_prod = np.r_[ROOM.T_set, df["T_prod_true"].to_numpy()]
    s = df["compressor_on"].to_numpy()[:n]
    heater = np.where((s == 0) & (df["P_el_W"].to_numpy()[:n] > 0),
                      p.defrost_W * p.defrost_air_frac, 0.0)
    door = df["door_open"].to_numpy()[:n] * FAULTS.door_q
    fouled = (scenario == "fouled_condenser") & (df["fault_active"].to_numpy()[:n] == 1)
    qc = np.where(fouled, ROOM.Qc * (1 - FAULTS.foul_loss), ROOM.Qc)
    gains = (ROOM.UA * (df["T_out"].to_numpy()[:n] - t_air[:n]) + heater + door).sum() * dt
    q_cool = (s * qc).sum() * dt          # to the air plus PCM refreezing
    d_u = p.C_air * (t_air[n] - t_air[0]) + p.C_prod * (t_prod[n] - t_prod[0])
    if pcm_kg > 0:
        d_u += (_pcm_enthalpy(df["T_pcm"].iloc[n], df["melt_frac"].iloc[n], pcm_kg)
                - pcm_kg * PCM.c_ice * PCM.T_pcm0)
    assert gains == pytest.approx(q_cool + d_u, rel=1e-9)
