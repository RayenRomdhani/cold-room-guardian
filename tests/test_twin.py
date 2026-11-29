"""Reproduction of the legacy step 2 / step 3 simulators by the unified twin."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from coldroom.config import PCM, ROOM, SCENARIOS
from coldroom.twin import simulate, stream, theory_cycle

REF = Path(__file__).parent / "reference"
ATOL = 1.5e-3   # references are stored with %.3f


def _runs(comp: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Durations (s) and states of the complete ON/OFF runs (first and last dropped)."""
    edges = np.r_[0, np.flatnonzero(np.diff(comp)) + 1, len(comp)]
    return (np.diff(edges) * ROOM.dt)[1:-1], comp[edges[:-1]][1:-1]


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_step2_reproduced(scenario: str) -> None:
    ref = pd.read_csv(REF / "step2" / f"{scenario}.csv.gz")
    df = simulate(scenario)
    assert len(df) == len(ref)
    cols = ["t_s", "T_room", "T_evap", "T_cond", "compressor_on", "current_A",
            "door_open", "T_out", "fault_active"]
    for c in cols:
        np.testing.assert_allclose(df[c].to_numpy(float), ref[c].to_numpy(float),
                                   atol=ATOL, err_msg=c)
    assert (df["scenario"] == scenario).all()


@pytest.mark.parametrize("case", list(PCM.cases))
def test_step3_reproduced(case: str) -> None:
    ref = pd.read_csv(REF / "step3" / f"power_cut_{case}.csv.gz")
    m = PCM.cases[case]
    if m == 0:
        df = simulate("power_cut", pcm_kg=0.0, hours=24, cut_h=4)
    else:
        df = simulate("power_cut", pcm_kg=m)
    assert len(df) == len(ref)
    for c in ["T_room", "T_evap", "T_cond", "compressor_on", "current_A", "T_pcm", "melt_frac"]:
        np.testing.assert_allclose(df[c].to_numpy(float), ref[c].to_numpy(float),
                                   atol=ATOL, err_msg=c, equal_nan=True)


def test_normal_duty_matches_theory() -> None:
    dur, st = _runs(simulate("normal", hours=24)["compressor_on"].to_numpy())
    t_on, t_off = dur[st == 1].mean(), dur[st == 0].mean()
    duty = t_on / (t_on + t_off)
    assert duty == pytest.approx(ROOM.UA * (ROOM.T_out - ROOM.T_set) / ROOM.Qc, rel=0.02)
    assert duty == pytest.approx(theory_cycle()["duty"], rel=0.02)


def test_normal_stats_match_reference() -> None:
    ref = json.loads((REF / "normal_stats.json").read_text())
    dur, st = _runs(simulate("normal", hours=24)["compressor_on"].to_numpy())
    assert dur[st == 1].mean() / 60 == pytest.approx(ref["mean_on_min"], abs=0.1)
    assert dur[st == 0].mean() / 60 == pytest.approx(ref["mean_off_min"], abs=0.1)
    th = theory_cycle()
    assert th["t_on_s"] / 60 == pytest.approx(ref["theory_on_min"], abs=0.1)
    assert th["t_off_s"] / 60 == pytest.approx(ref["theory_off_min"], abs=0.1)


def test_mains_ok_zero_only_during_cut() -> None:
    df = simulate("power_cut")
    cut = (df["t_s"] > 12 * 3600) & (df["t_s"] <= 15 * 3600)
    assert (df.loc[cut, "mains_ok"] == 0).all()
    assert (df.loc[~cut, "mains_ok"] == 1).all()
    assert (df.loc[cut, "compressor_on"] == 0).all()
    ev = df[df["event"] != ""]
    assert list(ev["event"]) == ["power_cut", "power_back"]
    assert (simulate("normal")["mains_ok"] == 1).all()
    assert list(simulate("door_open").query("event != ''")["event"]) == ["door_open"]


def test_stream_yields_same_rows_as_simulate() -> None:
    df = simulate("door_open", seed=3)
    rows = []
    for i, row in enumerate(stream("door_open", speed=0, seed=3)):
        rows.append(row)
        if i == 49:
            break
    got = pd.DataFrame(rows)
    pd.testing.assert_frame_equal(got, df.iloc[:50].reset_index(drop=True))
