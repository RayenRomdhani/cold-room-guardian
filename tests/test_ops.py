"""Operations layer: staggered restart, impact table, contract alerts and the HACCP daily log."""
from __future__ import annotations

import json
import math
from dataclasses import replace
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


def test_defrost_offsets_remove_the_later_peak(summary: dict) -> None:
    """Synchronised defrosts restart the compressors together later on; per-room offsets avoid it."""
    assert summary["peak_A_later_staggered"] > summary["peak_A_staggered"]
    assert summary["peak_A_later_staggered_defrost"] < summary["peak_A_later_staggered"]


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
    assert set(tab.scenario) == {"poster unit", "twin room", "both"}
    poster = tab[tab.scenario == "poster unit"].set_index("quantity").value
    saved = IMPACT.unit_power_kW * IMPACT.duty * IMPACT.hours_per_year * IMPACT.saving_fraction
    assert poster["energy saved"] == pytest.approx(saved)
    tnd = saved * IMPACT.tariff_TND_per_kWh
    assert poster["cost saved"] == pytest.approx(tnd)
    assert poster["payback"] == pytest.approx(IMPACT.device_cost_TND / (tnd / 12.0))
    twin = tab[tab.scenario == "twin room"].set_index("quantity").value
    assert 5.0 < twin["energy use, normal"] < 7.0
    assert twin["energy use, fouled condenser"] > twin["energy use, normal"]
    assert "fouling penalty (upper bound)" in twin.index
    assert "product loss avoided per cut" not in set(tab.quantity)        # no invented loss value
    both = tab[tab.scenario == "both"].set_index("quantity").value
    assert both["break-even stock value per cut"] == IMPACT.device_cost_TND


def test_impact_stock_value_only_when_given() -> None:
    """The owner's stock value appears, labelled OWNER INPUT, only when given."""
    tab = impact.annual_impact(s=replace(IMPACT_SCENARIOS, stock_value_TND=500.0))
    loss = tab[tab.quantity == "product loss avoided per cut"]
    assert len(loss) == 1 and loss.value.iloc[0] == 500.0
    assert loss.source.str.contains("OWNER INPUT").all()


def test_impact_sensitivity_low_high() -> None:
    """Low tariff / alternative CO2 factor give lower savings; unnoticed periods 30/90/180 days."""
    sens = impact.sensitivity()
    assert {"scenario", "quantity", "low", "high", "unit"} <= set(sens.columns)
    assert (sens.low <= sens.high).all()
    cost = sens.set_index("quantity").high
    days = IMPACT_SCENARIOS.unnoticed_days_sensitivity
    series = [cost[f"cost saved, fouling unnoticed {d:.0f} days"] for d in days]
    assert series == sorted(series) and len(set(series)) == len(days)


# =============== alerts ===============
def test_power_cut_alert_has_safe_time(cut_df: pd.DataFrame) -> None:
    """One power_cut alert with the (air) safe time counted from cut_start, then safe_time_low, power_back."""
    got = alerts.alerts_for(cut_df)
    cuts = [a for a in got if a.type == "power_cut"]
    assert len(cuts) == 1
    cut = cuts[0]
    assert cut.safe_time_min is not None and cut.severity == "critical"
    assert cut.safe_time_lo_min <= cut.safe_time_min <= cut.safe_time_hi_min
    assert cut.air_safe_time_min == cut.safe_time_min                      # no product forecast
    t_cut = cut_df.timestamp[cut_df.mains_ok.diff() == -1].iloc[0]
    assert cut.cut_start == t_cut.strftime("%Y-%m-%dT%H:%M:%S")
    assert pd.Timestamp(cut.time) - t_cut == pd.Timedelta(minutes=10)    # end of the forecast window
    until = (t_cut + pd.Timedelta(minutes=cut.safe_time_min)).strftime("%H:%M")   # floored: safe side
    assert f"safe until {until}" in cut.message
    types = [a.type for a in got]
    assert types.count("power_back") == 1 and types.count("safe_time_low") == 1
    assert types.index("power_cut") < types.index("safe_time_low") < types.index("power_back")


def _fake_product(minutes: float, status: str = "ok"):
    """Product forecaster stub with the coldroom.product output keys."""
    return lambda df, t_cut_s: {"prod_8C_min": minutes, "prod_8C_lo_min": minutes - 15.0,
                                "prod_8C_hi_min": minutes + 15.0, "prod_4C_min": minutes / 3,
                                "status": status}


def test_product_forecast_gives_food_safe_time(cut_df: pd.DataFrame) -> None:
    """With a product forecast, safe_time_* is the food 8 degC time; the air time is kept apart."""
    got = alerts.alerts_for(cut_df, forecaster=alerts.with_product(_fake_product(95.0)))
    cut = next(a for a in got if a.type == "power_cut")
    assert (cut.safe_time_min, cut.safe_time_lo_min, cut.safe_time_hi_min) == (95.0, 80.0, 110.0)
    assert cut.air_safe_time_min is not None and cut.air_safe_time_min < 60.0
    assert "1 h 35 min" in cut.message
    low = next(a for a in got if a.type == "safe_time_low")                # follows the food time
    assert pd.Timestamp(low.time) - pd.Timestamp(low.cut_start) == pd.Timedelta(minutes=95 - 30)
    assert low.value == pytest.approx(30.0)


def test_product_forecast_not_ok_falls_back_to_air(cut_df: pd.DataFrame) -> None:
    """A product forecast without status ok is ignored: safe_time_min = air safe time."""
    got = alerts.alerts_for(cut_df, forecaster=alerts.with_product(_fake_product(95.0, "no_tau")))
    cut = next(a for a in got if a.type == "power_cut")
    assert cut.safe_time_min == cut.air_safe_time_min


def test_live_power_cut_waits_for_window(cut_df: pd.DataFrame) -> None:
    """No power_cut before the window is complete; then one, with the id of the full-file alert."""
    t_cut = cut_df.timestamp[cut_df.mains_ok.diff() == -1].iloc[0]
    early = alerts.alerts_for(cut_df[cut_df.timestamp <= t_cut + pd.Timedelta(minutes=9)])
    assert [a for a in early if a.type == "power_cut"] == []
    ready = alerts.alerts_for(cut_df[cut_df.timestamp <= t_cut + pd.Timedelta(minutes=10)])
    full = alerts.alerts_for(cut_df)
    assert [a for a in ready if a.type == "power_cut"] == [a for a in full if a.type == "power_cut"]


def test_replay_on_growing_frame_sends_each_alert_once(cut_df: pd.DataFrame) -> None:
    """Live use: alerts_for replayed every 10 min on a growing frame; each alert is sent once."""
    dd, sent = alerts.Deduplicator(), []
    for end in pd.date_range("2026-11-26T11:50:00", "2026-11-26T16:00:00", freq="10min"):
        sent += dd.filter(alerts.alerts_for(cut_df[cut_df.timestamp <= end]))
    assert [a.type for a in sent] == ["power_cut", "safe_time_low", "power_back"]


def test_numeric_timestamps_and_boot_time(cut_df: pd.DataFrame) -> None:
    """Seconds-since-boot frames give seconds in time/id, or ISO times with boot_time."""
    fw = cut_df.assign(timestamp=cut_df.t_s)
    plain = alerts.alerts_for(fw)
    assert plain[0].time == f"{12 * 3600 + 10 + 600:.0f}"
    dated = alerts.alerts_for(fw, boot_time="2026-11-26T00:00:00")
    assert [a.id for a in dated] == [a.id for a in alerts.alerts_for(cut_df)]


def test_power_back_status_gives_no_countdown(cut_df: pd.DataFrame) -> None:
    """A forecast whose status is power_back yields no countdown, only the power_back alert."""
    got = alerts.alerts_for(cut_df, forecaster=lambda df, t_cut_s: {"status": "power_back"})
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


def test_stuck_defrost_heater_raises_no_cooling() -> None:
    """A defrost-like state (T_evap above T_room) lasting 60 min stops being excused after
    defrost_max_min, so no_cooling fires no_cooling_s later."""
    n = 360                                                    # 60 min at 10 s
    T = np.linspace(4.0, 9.0, n)
    df = pd.DataFrame({
        "timestamp": pd.date_range("2026-11-26 08:00:00", periods=n, freq="10s"),
        "T_room": T, "T_evap": T + 5.0, "T_cond": 30.0, "door_open": 0, "current_A": 0.0,
        "compressor_on": 0, "mains_ok": 1, "event": ""})
    got = alerts.alerts_for(df)
    assert [a.type for a in got] == ["no_cooling"]
    delay = pd.Timedelta(minutes=ALERTS.defrost_max_min) + pd.Timedelta(seconds=ALERTS.no_cooling_s)
    assert pd.Timestamp(got[0].time) - df.timestamp.iloc[0] == delay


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
        assert {"air_safe_time_min", "cut_start"} <= set(SCHEMA["properties"]) & set(d)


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
