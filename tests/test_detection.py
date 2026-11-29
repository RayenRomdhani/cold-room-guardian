"""Regression of the ported step-4 detection against the frozen legacy outputs."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pandas.testing as pdt
import pytest

from coldroom import detection, features
from coldroom import io as cio
from coldroom.config import DetectionConfig
from coldroom.twin import simulate
from tests.legacy import detection as legacy_det

REF = Path(__file__).resolve().parent / "reference" / "step4"


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory):
    """Legacy demo inputs: (normal paths, fault specs, holdout paths)."""
    return legacy_det.make_demo_inputs(str(tmp_path_factory.mktemp("demo")))


@pytest.fixture(scope="module")
def result(demo, tmp_path_factory: pytest.TempPathFactory) -> dict:
    normal, faults, hold = demo
    out = tmp_path_factory.mktemp("out")
    return detection.run_pipeline(normal, faults, hold, DetectionConfig(), auto_duty=True, out=out)


def test_pipeline_reproduces_legacy(result: dict) -> None:
    ref = pd.read_csv(REF / "detection_summary.csv", index_col="fault")
    got = result["summary"]
    assert list(got.index) == list(ref.index)
    assert list(got.columns) == list(ref.columns)
    for col in ref.columns:
        for fault in ref.index:
            a, b = got.loc[fault, col], ref.loc[fault, col]
            if pd.isna(b):
                assert pd.isna(a) or a == "", (fault, col)   # empty cells read back as NaN
            elif isinstance(b, str):
                assert a == b, (fault, col)
            else:
                assert float(a) == pytest.approx(float(b)), (fault, col)
    prof_ref = pd.read_csv(REF / "normal_profile.csv", index_col=0)
    pdt.assert_frame_equal(result["profile"].stats.round(4), prof_ref, atol=1e-4, rtol=0,
                           check_names=False)
    hold_ref = json.loads((REF / "holdout.json").read_text())
    assert result["holdout"] == {k: hold_ref[k] for k in ("rule_episodes", "if_episodes", "cycles")}
    assert result["cfg"].duty_rel == hold_ref["duty_rel_calibrated"]
    assert set(result["events"]) == set(ref.index)
    assert all(isinstance(t, float) for ev in result["events"].values() for _, t in ev)
    onset = 12.0 * 3600
    assert any(r == "door_open" and t >= onset for r, t in result["events"]["door_open"])


def test_sensitivity_table(demo) -> None:
    normal, faults, hold = demo
    cfg = DetectionConfig()
    got = detection.run_pipeline(normal, faults[:1], hold[:1], cfg, sensitivity=True)
    table = got["sensitivity"]
    assert list(table.fault.unique()) == [faults[0][0]]
    assert list(table.value) == list(cfg.sweep[faults[0][0]][1])
    assert "sensitivity" not in detection.run_pipeline(normal, faults[:1], hold[:1], cfg)


def test_writes_outputs(tmp_path: Path, demo) -> None:
    normal, faults, hold = demo
    detection.run_pipeline(normal, faults[:1], hold[:1], DetectionConfig(), out=tmp_path)
    assert (tmp_path / "detection_summary.csv").exists()
    assert (tmp_path / "normal_profile.csv").exists()
    assert (tmp_path / f"cycles_{faults[0][0]}.csv").exists()


def test_accepts_dataframes(demo, result: dict) -> None:
    normal, faults, hold = demo
    got = detection.run_pipeline([pd.read_csv(p) for p in normal],
                                 [(n, pd.read_csv(p), s) for n, p, s in faults],
                                 [pd.read_csv(p) for p in hold], DetectionConfig(), auto_duty=True)
    pdt.assert_frame_equal(got["summary"], result["summary"])
    assert got["holdout"] == result["holdout"]


def test_twin_csv_no_ambient_compensation(tmp_path: Path) -> None:
    cfg = DetectionConfig()
    tables = []
    for seed in range(3):
        p = tmp_path / f"twin_{seed}.csv"
        cio.write_common(simulate("normal", seed=seed), p)
        d = detection.load(p, cfg)
        tables.append((d, features.cycle_features(d)))
    assert detection.learn_profile(tables, cfg).use_amb is False


def test_direct_sensor_gates() -> None:
    """Inferred door / cut flags count only when the contact was open / mains off in the cycle."""
    t = np.arange(0.0, 1000.0, 10.0)
    df = pd.DataFrame(dict(t=t, door=np.where((t >= 100) & (t < 150), 1.0, 0.0),
                           power_ok=np.where(t >= 700, 0.0, 1.0)))
    c = pd.DataFrame(dict(start_s=[0.0, 300.0, 600.0], off_start_s=[200.0, 500.0, 650.0],
                          end_s=[300.0, 600.0, 900.0]))
    flags = np.ones(3, bool)
    legacy = detection.gate_flags(df, c, flags, flags, DetectionConfig())
    assert legacy[0].all() and legacy[1].all()                          # defaults: legacy behaviour
    cfg = DetectionConfig(door_contact_gates_cycle_rule=True, mains_gates_cut_rule=True)
    door, cut = detection.gate_flags(df, c, flags, flags, cfg)
    assert list(door) == [True, False, False] and list(cut) == [False, False, True]
    no_sensors = df.assign(door=np.nan, power_ok=np.nan)
    assert all(a.all() for a in detection.gate_flags(no_sensors, c, flags, flags, cfg))


def test_direct_cut_rule_gated_by_mains() -> None:
    """No current and warm air is a cut only while mains_ok == 0 when the gate is on."""
    t = np.arange(0.0, 600.0, 10.0)
    df = pd.DataFrame(dict(t=t, door=np.nan, current_A=0.0, T_room=9.0,
                           power_ok=np.where(t >= 300, 0.0, 1.0)))
    prof = detection.Profile(pd.DataFrame(), False, 0.0, np.nan, troom_hi=5.0, cur_off_A=0.2,
                             train=pd.DataFrame(), n_removed=0)
    legacy = [x for r, x in detection.direct_events(df, prof, DetectionConfig()) if r == "power_cut"]
    gated = [x for r, x in detection.direct_events(df, prof, DetectionConfig(mains_gates_cut_rule=True))
             if r == "power_cut"]
    assert min(legacy) == 0.0 and min(gated) == 300.0


def test_cycle_features(demo) -> None:
    d = detection.load(demo[0][0], DetectionConfig())
    c = features.cycle_features(d)
    assert list(c.columns) == features.CYCLE_COLS
    assert len(c) > 5
    t, temp = d.t.to_numpy(), d.T_room.to_numpy()
    assert np.isnan(features.slope_down(t, temp, 0, 2))
