"""Operations layer: staggered restart, impact table, contract alerts and the HACCP daily log."""
from __future__ import annotations

import json
import math
from pathlib import Path

import jsonschema
import numpy as np
import pandas as pd
import pytest

from coldroom import alerts, haccp, impact, restart, twin_v2
from coldroom.config import ALERTS, IMPACT, IMPACT_SCENARIOS, RESTART
from coldroom.io import write_common

DOCS = Path(__file__).resolve().parents[1] / "docs"
SCHEMA = json.loads((DOCS / "schemas" / "alert.json").read_text(encoding="utf-8"))


# =============== fixtures ===============
@pytest.fixture(scope="module")
def cut_df() -> pd.DataFrame:
    """v2 twin power cut: 12 h of normal history, a 3 h cut, then recovery."""
    return twin_v2.simulate("power_cut", hours=20.0, seed=1)


@pytest.fixture(scope="module")
def door_df() -> pd.DataFrame:
    """v2 twin door left open 30 min at 12 h."""
    return twin_v2.simulate("door_open", hours=16.0, seed=2)


@pytest.fixture(scope="module")
def summary() -> dict:
    """Restart study with the default parameters."""
    return restart.restart_summary()


# =============== restart ===============
def test_staggered_peak_lower(summary: dict) -> None:
    """Staggering the compressor starts lowers the peak current; recovery is finite."""
    assert summary["peak_A_staggered"] < summary["peak_A_simultaneous"]
    assert summary["peak_reduction_pct"] > 0
    # one compressor in inrush at a time, the others running
    one_inrush = (RESTART.inrush_factor + RESTART.n_rooms - 1) * summary["I_run_A"]
    assert summary["peak_A_staggered"] <= 1.1 * one_inrush
    assert 0 < summary["recovery_h"] < RESTART.post_h
    assert summary["max_T_room"] > 8.0          # a 3 h cut takes the air above the limit


def test_simultaneous_peak_is_all_inrush(summary: dict) -> None:
    """All rooms start on the same step: the peak is n rooms x inrush factor x running current."""
    expected = RESTART.n_rooms * RESTART.inrush_factor * summary["I_run_A"]
    assert summary["peak_A_simultaneous"] == pytest.approx(expected, rel=0.05)


def test_staggered_starts_are_delay_apart() -> None:
    """Each compressor starts at least delay_s after the previous one in the staggered run."""
    df = restart.simulate_restart(staggered=True, delay_s=60.0)
    starts = np.sort(df.attrs["first_start_s"])
    assert np.all(np.diff(starts) >= 60.0 - 1e-9)
    assert {"t_s", "I_total_A", "n_running"} <= set(df.columns)


# =============== impact ===============
def test_impact_rows_have_source_or_assumption() -> None:
    """Every row carries a formula and a source or an ASSUMPTION label; numbers follow the formulas."""
    tab = impact.annual_impact()
    assert {"scenario", "quantity", "value", "unit", "formula", "source"} <= set(tab.columns)
    assert (tab.formula.str.len() > 0).all() and (tab.source.str.len() > 0).all()
    assert set(tab.scenario) == {"poster unit", "twin room"}
    poster = tab[tab.scenario == "poster unit"].set_index("quantity").value
    saved = IMPACT.unit_power_kW * IMPACT.duty * IMPACT.hours_per_year * IMPACT.saving_fraction
    assert poster["energy saved"] == pytest.approx(saved)
    tnd = saved * IMPACT.tariff_TND_per_kWh
    assert poster["cost saved"] == pytest.approx(tnd)
    assert poster["payback"] == pytest.approx(IMPACT.device_cost_TND / (tnd / 12.0))
    twin = tab[tab.scenario == "twin room"].set_index("quantity").value
    assert 5.0 < twin["energy use, normal"] < 7.0
    assert twin["energy use, fouled condenser"] > twin["energy use, normal"]
    loss = tab[tab.quantity == "product loss avoided per cut"]
    assert loss.source.str.contains("ASSUMPTION").all()
    assert loss.value.iloc[0] == IMPACT_SCENARIOS.product_value_TND


def test_impact_sensitivity_low_high() -> None:
    """Low tariff / alternative CO2 factor give lower savings than the central values."""
    sens = impact.sensitivity()
    assert {"scenario", "quantity", "low", "high", "unit"} <= set(sens.columns)
    assert (sens.low <= sens.high).all()


# =============== alerts ===============
def test_power_cut_alert_has_safe_time(cut_df: pd.DataFrame) -> None:
    """One power_cut alert with a safe time, then safe_time_low and power_back."""
    got = alerts.alerts_for(cut_df)
    cuts = [a for a in got if a.type == "power_cut"]
    assert len(cuts) == 1
    assert cuts[0].safe_time_min is not None and cuts[0].severity == "critical"
    assert cuts[0].safe_time_lo_min <= cuts[0].safe_time_min <= cuts[0].safe_time_hi_min
    types = [a.type for a in got]
    assert types.count("power_back") == 1 and types.count("safe_time_low") == 1
    assert types.index("power_cut") < types.index("safe_time_low") < types.index("power_back")


def test_power_back_status_gives_no_countdown(cut_df: pd.DataFrame) -> None:
    """A forecast whose status is power_back yields no countdown, only the power_back alert."""
    got = alerts.alerts_for(cut_df, safetime={"status": "power_back"})
    types = [a.type for a in got]
    assert "power_cut" not in types and "safe_time_low" not in types
    assert types.count("power_back") == 1


def test_door_alarm_from_contact(door_df: pd.DataFrame) -> None:
    """A 30 min door opening raises one door_alarm after the contract's 2 min."""
    got = [a for a in alerts.alerts_for(door_df) if a.type == "door_alarm"]
    assert len(got) == 1 and got[0].severity == "warning"
    t_open = door_df.timestamp[door_df.door_open.diff() == 1].iloc[0]
    assert pd.Timestamp(got[0].time) - t_open == pd.Timedelta(seconds=ALERTS.door_alarm_s)


def test_detections_map_to_contract_types(door_df: pd.DataFrame) -> None:
    """Detection rule names map to the contract vocabulary; rules without a type are ignored."""
    dets = [("fouled_condenser", 8 * 3600.0), ("refrigerant_leak", 9 * 3600.0), ("iforest", 10 * 3600.0)]
    got = alerts.alerts_for(door_df, detections=dets)
    types = {a.type for a in got}
    assert {"maintenance_fouled_condenser", "maintenance_refrigerant_leak"} <= types
    assert all(a.severity == "warning" for a in got if a.type.startswith("maintenance_"))


def _no_cooling_df() -> pd.DataFrame:
    """Mains present, compressor stuck off, room warming: 30 min at 10 s."""
    n = 180
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-11-26 08:00:00", periods=n, freq="10s"),
        "T_room": np.linspace(4.0, 9.0, n), "T_evap": 5.0, "T_cond": 30.0, "door_open": 0,
        "current_A": 0.0, "compressor_on": 0, "mains_ok": 1, "event": ""})


def test_no_cooling_alert() -> None:
    """Mains on, compressor off and T_room above set point + 2 degC for 10 min: no_cooling."""
    got = alerts.alerts_for(_no_cooling_df())
    assert [a.type for a in got] == ["no_cooling"]
    assert got[0].severity == "critical"


def test_normal_twin_raises_no_alert() -> None:
    """48 h of normal operation (with timer defrosts) raise no alert, in particular no no_cooling."""
    assert alerts.alerts_for(twin_v2.simulate("normal", seed=1)) == []


def test_every_alert_matches_schema(cut_df: pd.DataFrame, door_df: pd.DataFrame) -> None:
    """Every produced alert validates against docs/schemas/alert.json and is strict JSON."""
    dets = [("fouled_condenser", 8 * 3600.0), ("refrigerant_leak", 9 * 3600.0)]
    produced = (alerts.alerts_for(cut_df) + alerts.alerts_for(door_df, detections=dets)
                + alerts.alerts_for(_no_cooling_df()))
    assert {a.type for a in produced} == set(SCHEMA["properties"]["type"]["enum"])
    for a in produced:
        d = a.to_dict()
        jsonschema.validate(d, SCHEMA)
        json.dumps(d, allow_nan=False)
        assert d["id"] == f"{d['room']}-{d['type']}-{d['time']}"
        assert d["severity"] == alerts.SEVERITY[d["type"]]


def test_messages_cover_every_type() -> None:
    """One message template and one action per contract type."""
    vocab = set(SCHEMA["properties"]["type"]["enum"])
    assert set(alerts.MESSAGES) == vocab and set(alerts.ACTIONS) == vocab


def _alert(kind: str, t: str, room: str = "room-1") -> alerts.Alert:
    """Minimal alert of one type at an ISO time."""
    return alerts.Alert(id=f"{room}-{kind}-{t}", type=kind, severity=alerts.SEVERITY[kind], time=t,
                        room=room, value=None, unit="", safe_time_min=None, safe_time_lo_min=None,
                        safe_time_hi_min=None, message="m", action="a")


def test_dedup_blocks_repeat_within_900s() -> None:
    """Same type, same room: blocked within 900 s unless another type was raised in between."""
    seq = [_alert("door_alarm", "2026-11-26T10:00:00"),
           _alert("door_alarm", "2026-11-26T10:05:00"),            # blocked (300 s)
           _alert("door_alarm", "2026-11-26T10:05:00", "room-2"),  # other room: sent
           _alert("door_alarm", "2026-11-26T10:15:01"),            # 901 s after the last send
           _alert("power_cut", "2026-11-26T10:16:00"),
           _alert("door_alarm", "2026-11-26T10:17:00")]            # situation changed: sent
    sent = alerts.Deduplicator(min_interval_s=900.0).filter(seq)
    assert [(a.room, a.time) for a in sent] == [
        ("room-1", "2026-11-26T10:00:00"), ("room-2", "2026-11-26T10:05:00"),
        ("room-1", "2026-11-26T10:15:01"), ("room-1", "2026-11-26T10:16:00"),
        ("room-1", "2026-11-26T10:17:00")]


def test_dedup_keeps_state_between_calls() -> None:
    """A live caller filtering one alert at a time gets the same result."""
    dd = alerts.Deduplicator()
    assert dd.filter([_alert("power_cut", "2026-11-26T10:00:00")])
    assert not dd.filter([_alert("power_cut", "2026-11-26T10:10:00")])


# =============== HACCP ===============
def test_haccp_counts_one_cut() -> None:
    """Twin power cut (48 h default): one cut of 180 min on day 1, no door openings."""
    df = twin_v2.simulate("power_cut", seed=1)
    log = haccp.daily_log(df, alerts.alerts_for(df))
    assert str(log.day.iloc[0]) == "2026-11-26" and log.power_cuts.iloc[0] == 1
    assert log.power_cuts.sum() == 1
    assert log.power_cut_min.sum() == pytest.approx(180.0, abs=1.0)
    assert log.door_openings.sum() == 0 and log.alerts.sum() >= 2
    day1 = log.iloc[0]
    assert day1.T_min <= day1.T_mean <= day1.T_max


def test_haccp_door_opening_and_iso_strings(door_df: pd.DataFrame, tmp_path: Path) -> None:
    """One 30 min door opening; ISO string timestamps (raw CSV) give the same log."""
    log = haccp.daily_log(door_df)
    assert log.door_openings.sum() == 1
    assert log.door_open_min.sum() == pytest.approx(30.0, abs=1 / 6)
    assert (log.alerts == 0).all()
    path = tmp_path / "door.csv"
    write_common(door_df, path)
    raw = pd.read_csv(path)                    # timestamps stay strings
    pd.testing.assert_frame_equal(haccp.daily_log(raw)[["door_openings", "power_cuts"]],
                                  log[["door_openings", "power_cuts"]])
    assert math.isclose(haccp.daily_log(raw).door_open_min.sum(), log.door_open_min.sum())
