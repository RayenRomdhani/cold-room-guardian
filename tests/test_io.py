"""Tests of the common-format reader/writer and the merged legacy loader."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pandas.testing as pdt

from coldroom import io as cio
from coldroom.config import DetectionConfig, SafeTimeConfig
from tests.legacy import detection as legacy_det
from tests.legacy import safetime as legacy_st

REF = Path(__file__).resolve().parent / "reference" / "step2" / "fouled_condenser.csv.gz"


def test_normalise_matches_legacy_detection_loader() -> None:
    cfg = DetectionConfig()
    old = legacy_det.load_csv(REF, legacy_det.Config())
    new = cio.normalise(pd.read_csv(REF), cio.DETECTION_ROLES, min_rows=10,
                        min_run_s=cfg.min_run_s, gap_factor=cfg.gap_factor)
    cols = ["t", "T_room", "T_cond", "T_evap", "T_amb", "current_A", "compressor_on",
            "door", "fault", "seg"]
    pdt.assert_frame_equal(new[cols], old[cols])
    assert new.attrs["dt"] == old.attrs["dt"]


def test_normalise_matches_legacy_safetime_loader() -> None:
    cfg = SafeTimeConfig()
    old = legacy_st.load_csv(REF, legacy_st.Config())
    new = cio.normalise(pd.read_csv(REF), cio.SAFETIME_ROLES, min_rows=20,
                        min_run_s=cfg.min_run_s, gap_factor=cfg.gap_factor, t_out_default=cfg.t_out)
    cols = ["t", "T_room", "T_out", "compressor_on", "power_ok", "seg"]
    pdt.assert_frame_equal(new[cols], old[cols])
    assert new.attrs["dt"] == old.attrs["dt"]
    assert new.attrs["has_tout"] == old.attrs["has_tout"]


def _firmware_frame(ts: list) -> pd.DataFrame:
    n = len(ts)
    return pd.DataFrame({"timestamp": ts, "T_room": np.linspace(3, 4, n),
                         "compressor_on": [0] * n})


def test_iso_and_boot_seconds_timestamp() -> None:
    kw = dict(min_rows=3, min_run_s=0.0, gap_factor=5.0)
    boot = cio.normalise(_firmware_frame([0, 10, 20]), cio.DETECTION_ROLES, **kw)
    iso = cio.normalise(_firmware_frame(["2026-11-26T12:00:00", "2026-11-26T12:00:10",
                                         "2026-11-26T12:00:20"]), cio.DETECTION_ROLES, **kw)
    assert boot.t.tolist() == [0, 10, 20]
    assert iso.t.tolist() == [0, 10, 20]


def test_parsed_datetime_column_is_not_read_as_nanoseconds() -> None:
    df = _firmware_frame(pd.to_datetime(["2026-11-26T12:00:00", "2026-11-26T12:00:10",
                                         "2026-11-26T12:00:20"]))
    out = cio.normalise(df, cio.DETECTION_ROLES, min_rows=3, min_run_s=0.0, gap_factor=5.0)
    assert out.t.tolist() == [0, 10, 20]


def test_empty_event_cells(tmp_path: Path) -> None:
    df = pd.DataFrame({"timestamp": pd.date_range("2026-11-26", periods=3, freq="10s"),
                       "T_room": [3.0, 3.1, 3.2], "event": ["", "power_cut", ""],
                       "scenario": ["x"] * 3})
    p = tmp_path / "a.csv"
    cio.write_common(df, p)
    text = p.read_text().splitlines()
    assert text[0] == "timestamp,T_room,event,scenario"
    assert text[1] == "2026-11-26T00:00:00,3.000,,x"
    back = cio.read_common(p)
    assert back.event.tolist() == ["", "power_cut", ""]
    assert pd.api.types.is_datetime64_any_dtype(back.timestamp)
    assert list(back.columns) == list(df.columns)


def test_write_common_orders_common_columns_first(tmp_path: Path) -> None:
    df = pd.DataFrame({"scenario": ["n"], "event": [""], "T_room": [3.0],
                       "timestamp": ["2026-11-26T00:00:00"]})
    p = tmp_path / "b.csv"
    cio.write_common(df, p)
    assert p.read_text().splitlines()[0] == "timestamp,T_room,event,scenario"


def test_read_common_keeps_boot_seconds(tmp_path: Path) -> None:
    p = tmp_path / "c.csv"
    p.write_text("timestamp,T_room,event\n0,3.0,\n10,3.1,power_cut\n")
    back = cio.read_common(p)
    assert back.timestamp.tolist() == [0, 10]
    assert back.event.tolist() == ["", "power_cut"]


def test_detection_roles_ignore_T_out() -> None:
    raw = pd.DataFrame({"t_s": np.arange(0, 200, 10.0), "T_room": 3.0,
                        "T_out": 25.0, "compressor_on": 0})
    out = cio.normalise(raw, cio.DETECTION_ROLES, min_rows=10, min_run_s=0.0, gap_factor=5.0)
    assert out.T_amb.isna().all()
    st = cio.normalise(raw, cio.SAFETIME_ROLES, min_rows=10, min_run_s=0.0, gap_factor=5.0)
    assert (st.T_out == 25.0).all()


def test_debounce_merges_short_runs() -> None:
    s = np.array([1, 1, 1, 0, 1, 1, 1, 1])
    t = np.arange(8) * 10.0
    assert cio.debounce(s, t, 30.0).tolist() == [1] * 8
