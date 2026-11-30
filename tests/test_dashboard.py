"""Dashboard, Telegram bot and alert engine (dashboard/): pure helpers, dry-run bot, engine, app start."""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

import jsonschema
import pandas as pd
import pytest
import requests

from coldroom import alerts as calerts
from coldroom import twin_v2
from coldroom.config import ALERTS, SafeTimeConfig
from dashboard import analysis, state, telegram_bot
from dashboard.alert_engine import AlertEngine

ROOT = Path(__file__).resolve().parents[1]
ALERT_SCHEMA = json.loads((ROOT / "docs" / "schemas" / "alert.json").read_text(encoding="utf-8"))
EXAMPLES = ROOT / "docs" / "examples"
PREFIX = "test/crg"
FAKE_TOKEN = "123456:TEST-not-a-real-token"


# =============== fixtures ===============
@pytest.fixture(scope="module")
def cut_df() -> pd.DataFrame:
    """v2 twin power cut at 2.5 h (enough OFF cycles to learn tau), 1 h long, then recovery."""
    return twin_v2.simulate("power_cut", onset_h=2.5, cut_h=1.0, hours=4.5, seed=1)


@pytest.fixture(scope="module")
def cut_start(cut_df: pd.DataFrame) -> pd.Timestamp:
    """Timestamp of the first row without mains."""
    return cut_df.timestamp[cut_df.mains_ok.diff() == -1].iloc[0]


def sensors_payload(row: dict) -> dict:
    """``twin/sensors`` message of one twin row (same fields as scripts/twin_publisher.py)."""
    return {"t": pd.Timestamp(row["timestamp"]).strftime("%Y-%m-%dT%H:%M:%S"),
            "T_room": float(row["T_room"]), "T_evap": float(row["T_evap"]),
            "T_cond": float(row["T_cond"]), "door_open": int(row["door_open"]),
            "current_A": max(float(row["current_A"]), 0.0), "mains_ok": int(row["mains_ok"]),
            "T_out": float(row["T_out"])}


def data_payload(t: str, T: float = 3.4, mains: int = 1, door: int = 0) -> dict:
    """``guardian/data`` message (docs/examples/data.json with a few fields changed)."""
    base = json.loads((EXAMPLES / "data.json").read_text(encoding="utf-8"))
    base.update(timestamp=t, T_room=T, mains_ok=mains, door_open=door)
    return base


# =============== payload -> row ===============
def test_topics_follow_the_contract() -> None:
    """The four topics of docs/interfaces.md 2 under the prefix."""
    assert state.topics("coldroom/7ara") == {
        "data": "coldroom/7ara/guardian/data", "events": "coldroom/7ara/guardian/events",
        "alerts": "coldroom/7ara/guardian/alerts", "sensors": "coldroom/7ara/twin/sensors"}


def test_sensors_row_derives_compressor_state() -> None:
    """twin/sensors has no compressor_on: 1 when mains present and current > 0.5 A (contract 1)."""
    msg = json.loads((EXAMPLES / "sensors.json").read_text(encoding="utf-8"))
    row = state.row_from_payload("sensors", msg)
    assert row["timestamp"] == msg["t"] and row["compressor_on"] == 1 and row["event"] == ""
    assert row["room"] == state.ROOM_DEFAULT and row["T_out"] is None
    off = state.row_from_payload("sensors", {**msg, "current_A": 0.2})
    assert off["compressor_on"] == 0
    cut = state.row_from_payload("sensors", {**msg, "mains_ok": 0, "current_A": 1.2})
    assert cut["compressor_on"] == 0


def test_bad_payloads_are_rejected() -> None:
    """Missing fields or non-numbers give None, never an exception."""
    assert state.row_from_payload("data", {"room": "room-1"}) is None
    assert state.row_from_payload("data", {**data_payload("2026-11-26T12:00:10"), "T_room": "hot"}) is None
    assert state.alert_from_payload({"id": "x"}) is None
    good = json.loads((EXAMPLES / "alert_power_cut.json").read_text(encoding="utf-8"))
    a = state.alert_from_payload(good)
    assert isinstance(a, calerts.Alert) and a.safe_time_min == good["safe_time_min"]


# =============== buffer ===============
def test_buffer_prefers_esp32_data_over_twin_sensors() -> None:
    """While guardian/data arrives, twin/sensors rows are ignored (fallback only)."""
    now = [0.0]
    buf = state.Buffer(clock=lambda: now[0])
    sensors = json.loads((EXAMPLES / "sensors.json").read_text(encoding="utf-8"))
    assert buf.add("sensors", sensors)
    assert buf.snapshot().source == "twin"
    assert buf.add("data", data_payload("2026-11-26T12:00:20"))
    assert not buf.add("sensors", {**sensors, "t": "2026-11-26T12:00:30"})
    snap = buf.snapshot()
    assert snap.source == "esp32" and len(snap.rows) == 2
    now[0] = state.FALLBACK_S + 1.0          # ESP32 silent: the twin feed is used again
    assert buf.add("sensors", {**sensors, "t": "2026-11-26T12:00:40"})


def test_buffer_is_thread_safe_and_bounded() -> None:
    """Concurrent writers lose nothing up to maxlen; the oldest rows are dropped after that."""
    buf = state.Buffer(maxlen=500)

    def writer(k: int) -> None:
        for i in range(100):
            s = k * 100 + i
            buf.add("data", data_payload((pd.Timestamp("2026-11-26") + pd.Timedelta(seconds=s))
                                         .strftime("%Y-%m-%dT%H:%M:%S")))
    threads = [threading.Thread(target=writer, args=(k,)) for k in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(buf.snapshot().rows) == 400
    writer(4), writer(5)
    assert len(buf.snapshot().rows) == 500


def test_buffer_resets_when_the_clock_goes_back() -> None:
    """A restarted publisher (time far in the past) starts a new recording."""
    buf = state.Buffer()
    buf.add("data", data_payload("2026-11-26T12:00:10"))
    buf.add("data", data_payload("2026-11-26T12:00:20"))
    buf.add("data", data_payload("2026-11-26T00:00:10"))
    assert [r["timestamp"] for r in buf.snapshot().rows] == ["2026-11-26T00:00:10"]


def test_buffer_keeps_events_and_valid_alerts() -> None:
    """guardian/events and guardian/alerts are stored; invalid alerts are dropped."""
    buf = state.Buffer()
    buf.add("events", json.loads((EXAMPLES / "event.json").read_text(encoding="utf-8")))
    buf.add("alerts", json.loads((EXAMPLES / "alert_door_alarm.json").read_text(encoding="utf-8")))
    assert not buf.add("alerts", {"type": "door_alarm"})
    snap = buf.snapshot()
    assert snap.events[0]["event"] == "power_cut" and [a.type for a in snap.alerts] == ["door_alarm"]


# =============== frame, KPIs ===============
def test_frame_sorts_and_drops_repeated_timestamps() -> None:
    """Rows become a common-format frame, sorted, one row per timestamp (last wins)."""
    rows = [state.row_from_payload("data", data_payload(t, T)) for t, T in
            [("2026-11-26T12:00:20", 3.5), ("2026-11-26T12:00:10", 3.4), ("2026-11-26T12:00:20", 3.6)]]
    df = state.to_frame(rows)
    assert list(df.T_room) == [3.4, 3.6]
    assert pd.api.types.is_datetime64_any_dtype(df.timestamp)
    assert list(df.columns[:9]) == ["timestamp", "T_room", "T_evap", "T_cond", "door_open", "current_A",
                                    "compressor_on", "mains_ok", "event"]


def test_kpis_of_the_last_row(cut_df: pd.DataFrame, cut_start: pd.Timestamp) -> None:
    """KPIs: last air, evaporator, ambient, states; food lags the air during the cut."""
    df = cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=30)]
    k = state.kpis(df)
    last = df.iloc[-1]
    assert k.T_room == pytest.approx(last.T_room) and k.T_out == pytest.approx(last.T_out)
    assert k.mains_ok is False and k.compressor_on is False and k.door_open is False
    assert k.T_food < k.T_room                      # warming air, the food follows slowly
    assert state.kpis(df.drop(columns=["T_out"])).T_out is None
    assert state.kpis(df.iloc[:0]) is None


def test_formatting_helpers() -> None:
    """Clock and duration texts used on screen and in Telegram (brief format "2 h 40 min")."""
    assert state.fmt_duration(160.4) == "2 h 40 min"
    assert state.fmt_clock(pd.Timestamp("2026-11-26T14:42:59")) == "14:42"


# =============== analysis, countdown, banner ===============
def test_product_forecaster_never_raises_without_history(cut_df: pd.DataFrame, cut_start: pd.Timestamp) -> None:
    """Too little history for tau: status no_tau with NaN, not an exception."""
    short = cut_df[(cut_df.timestamp >= cut_start - pd.Timedelta(minutes=20))
                   & (cut_df.timestamp <= cut_start + pd.Timedelta(minutes=10))]
    t_cut = (cut_start - short.timestamp.iloc[0]).total_seconds()
    got = analysis.product_forecaster(0.0)(short, t_cut)
    assert got["status"] != "ok"


def test_analyzer_gives_food_safe_time_with_band(cut_df: pd.DataFrame, cut_start: pd.Timestamp) -> None:
    """power_cut alert from alerts_for + with_product: food safe time, a band around it, air apart."""
    an = analysis.Analyzer(m_ice=0.0, maintenance=False)
    got = an.alerts(cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=15)])
    cut = next(a for a in got if a.type == "power_cut")
    jsonschema.validate(cut.to_dict(), ALERT_SCHEMA)
    assert cut.safe_time_lo_min <= cut.safe_time_min <= cut.safe_time_hi_min
    assert cut.air_safe_time_min is not None and cut.safe_time_min != cut.air_safe_time_min
    assert an.error is None


def test_countdown_estimating_then_active(cut_df: pd.DataFrame, cut_start: pd.Timestamp) -> None:
    """Before the 10 min window: estimating; after it: safe until cut_start + safe time."""
    an = analysis.Analyzer(m_ice=0.0, maintenance=False)
    early = cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=5)]
    cd = state.countdown(early, an.alerts(early))
    assert cd.state == "estimating" and cd.cut_start == cut_start
    assert cd.ready_at == cut_start + pd.Timedelta(minutes=SafeTimeConfig().window_min)
    late = cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=20)]
    al = an.alerts(late)
    cd = state.countdown(late, al)
    pc = next(a for a in al if a.type == "power_cut")
    assert cd.state == "active" and cd.basis == "food"
    assert cd.safe_until == cut_start + pd.Timedelta(minutes=pc.safe_time_min)
    assert cd.lo_until <= cd.safe_until <= cd.hi_until
    assert cd.minutes_left == pytest.approx(pc.safe_time_min - 20.0, abs=0.2)
    assert state.countdown(cut_df, an.alerts(cut_df)) is None          # power is back


def test_banner_levels(cut_df: pd.DataFrame, cut_start: pd.Timestamp) -> None:
    """Green when normal, red during a cut, orange after a door alarm (brief: Normal/Warning/Fault)."""
    before = cut_df[cut_df.timestamp < cut_start]
    assert state.banner(before, []).level == "ok"
    during = cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=2)]
    b = state.banner(during, [])
    assert b.level == "critical" and b.color == state.PALETTE["critical"]
    door = json.loads((EXAMPLES / "alert_door_alarm.json").read_text(encoding="utf-8"))
    t = pd.Timestamp(before.timestamp.iloc[-1])
    a = state.alert_from_payload({**door, "time": t.strftime("%Y-%m-%dT%H:%M:%S")})
    assert state.banner(before, [a]).level == "warning"


def test_alert_feed_rows_are_plain_language() -> None:
    """Feed rows: time, severity, plain type label, message and action of the record."""
    a = state.alert_from_payload(json.loads((EXAMPLES / "alert_power_cut.json").read_text(encoding="utf-8")))
    (row,) = state.alert_rows([a])
    assert row["Type"] == state.TYPE_LABELS["power_cut"] and row["Severity"] == "critical"
    assert row["Message"] == a.message and row["What to do"] == a.action and row["Time"] == "12:10"


# =============== Telegram bot ===============
def test_format_alert_has_message_and_action_once() -> None:
    """The text sent is the record's message plus its action (not repeated when already in it)."""
    door = state.alert_from_payload(json.loads((EXAMPLES / "alert_door_alarm.json").read_text(encoding="utf-8")))
    text = telegram_bot.format_alert(door)
    assert door.message in text and door.action in text
    cut = state.alert_from_payload(json.loads((EXAMPLES / "alert_power_cut.json").read_text(encoding="utf-8")))
    assert telegram_bot.format_alert(cut).count(cut.action) == 1


class FakeSession:
    """Stands in for requests: records calls, optionally fails."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.fail = fail

    def post(self, url: str, data: dict | None = None, timeout: float | None = None):
        self.calls.append(("post", url, data or {}))
        if self.fail:
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}")
        return FakeResponse({"ok": True, "result": {}})

    def get(self, url: str, params: dict | None = None, timeout: float | None = None):
        self.calls.append(("get", url, params or {}))
        if self.fail:
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}")
        return FakeResponse({"ok": True, "result": []})


class FakeResponse:
    """Minimal response with ``ok``, ``status_code`` and ``json``."""

    def __init__(self, body: dict, status: int = 200) -> None:
        self.body, self.status_code, self.ok = body, status, status < 400

    def json(self) -> dict:
        return self.body


def test_dry_run_prints_and_never_sends(capsys: pytest.CaptureFixture[str]) -> None:
    """Without a token the bot prints what it would send and makes no HTTP call."""
    session = FakeSession()
    tg = telegram_bot.Telegram(token=None, chat_id=None, session=session)
    assert tg.dry_run
    door = state.alert_from_payload(json.loads((EXAMPLES / "alert_door_alarm.json").read_text(encoding="utf-8")))
    assert tg.send(telegram_bot.format_alert(door))
    assert session.calls == []
    out = capsys.readouterr().out
    assert "DRY RUN" in out and door.message in out


def test_send_uses_chat_id_and_backs_off_without_leaking_the_token(caplog: pytest.LogCaptureFixture) -> None:
    """sendMessage to the chat id; on network loss: no crash, message kept, delay doubles, token hidden."""
    ok = FakeSession()
    tg = telegram_bot.Telegram(token=FAKE_TOKEN, chat_id="42", session=ok, clock=lambda: 0.0)
    assert tg.send("hello")
    (kind, url, data), = ok.calls
    assert kind == "post" and url.endswith("/sendMessage") and data == {"chat_id": "42", "text": "hello"}

    now = [0.0]
    bad = FakeSession(fail=True)
    tg = telegram_bot.Telegram(token=FAKE_TOKEN, chat_id="42", session=bad, clock=lambda: now[0])
    with caplog.at_level(logging.DEBUG):
        assert not tg.send("first")
        first_delay = tg.backoff.delay
        assert tg.pending == 1
        assert tg.flush() == 0 and len(bad.calls) == 1      # still waiting: no new attempt
        now[0] += first_delay + 0.1
        tg.flush()
        assert tg.backoff.delay > first_delay and len(bad.calls) == 2
    assert FAKE_TOKEN not in caplog.text
    bad.fail = False
    now[0] += tg.backoff.delay + 0.1
    assert tg.flush() == 1 and tg.pending == 0


def test_telegram_settings_come_from_dotenv_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """TELEGRAM_* are read from the .env file, not from the process environment."""
    monkeypatch.setenv("TELEGRAM_TOKEN", FAKE_TOKEN)
    env = tmp_path / ".env"
    env.write_text("TELEGRAM_TOKEN=\nTELEGRAM_CHAT_ID=\n", encoding="utf-8")
    assert telegram_bot.load_telegram_config(env) == (None, None)
    env.write_text(f"TELEGRAM_TOKEN={FAKE_TOKEN}\nTELEGRAM_CHAT_ID=42\n", encoding="utf-8")
    assert telegram_bot.load_telegram_config(env) == (FAKE_TOKEN, "42")
    assert telegram_bot.load_telegram_config(tmp_path / "missing.env") == (None, None)


def test_bot_sends_each_new_alert_once(capsys: pytest.CaptureFixture[str]) -> None:
    """Alerts received twice (same id) are sent once (Deduplicator)."""
    bot = telegram_bot.Bot(telegram_bot.Telegram(None, None, session=FakeSession()))
    payload = json.loads((EXAMPLES / "alert_power_cut.json").read_text(encoding="utf-8"))
    bot.on_message(f"{PREFIX}/guardian/alerts", payload, PREFIX)
    bot.on_message(f"{PREFIX}/guardian/alerts", payload, PREFIX)
    assert bot.step() == 1 and bot.step() == 0
    assert capsys.readouterr().out.count(payload["message"]) == 1


def test_status_command_replies_with_temperatures_and_safe_time(cut_df: pd.DataFrame,
                                                                cut_start: pd.Timestamp) -> None:
    """/status from the owner's chat: latest temperatures and, during a cut, the safe time."""
    session = FakeSession()
    tg = telegram_bot.Telegram(FAKE_TOKEN, "42", session=session)
    bot = telegram_bot.Bot(tg, analyzer=analysis.Analyzer(maintenance=False))
    for row in cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=20)].to_dict("records"):
        bot.on_message(f"{PREFIX}/twin/sensors", sensors_payload(row), PREFIX)
    bot.step()
    session.calls.clear()
    bot.handle_update({"update_id": 7, "message": {"chat": {"id": 42}, "text": "/status"}})
    (_, _, data), = session.calls
    assert "Room air" in data["text"] and "Food" in data["text"] and "safe until" in data["text"]
    bot.handle_update({"update_id": 8, "message": {"chat": {"id": 99}, "text": "/status"}})
    assert len(session.calls) == 1                          # other chats are ignored


# =============== alert engine ===============
def test_alert_engine_publishes_schema_valid_alerts(cut_df: pd.DataFrame) -> None:
    """Twin power_cut replay through a fake MQTT client: power_cut and power_back, each once, valid."""
    published: list[tuple[str, str]] = []
    engine = AlertEngine(lambda topic, payload: published.append((topic, payload)), PREFIX,
                         analysis.Analyzer(maintenance=False))
    for i, row in enumerate(cut_df.to_dict("records")):
        engine.on_message(f"{PREFIX}/twin/sensors", json.dumps(sensors_payload(row)).encode())
        if i % 30 == 0:
            engine.step()
    engine.step()
    assert published and {t for t, _ in published} == {f"{PREFIX}/guardian/alerts"}
    recs = [json.loads(p) for _, p in published]
    for r in recs:
        jsonschema.validate(r, ALERT_SCHEMA)
    types = [r["type"] for r in recs]
    assert types.count("power_cut") == 1 and types.count("power_back") == 1
    assert len({r["id"] for r in recs}) == len(recs)


# =============== the Streamlit app starts ===============
def test_app_runs_in_replay_mode() -> None:
    """streamlit.testing AppTest: the app renders in REPLAY mode without an exception, countdown shown."""
    from streamlit.testing.v1 import AppTest
    csv = ROOT / "data" / "generated" / "power_cut.csv"
    if not csv.exists():
        pytest.skip("data/generated/power_cut.csv not generated")
    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=120)
    at.session_state["source"] = "Replay"
    at.session_state["replay_file"] = str(csv)
    at.session_state["start_h"] = 12.5
    at.session_state["playing"] = False
    at.run()
    assert not at.exception, at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Cold-Room Guardian" in text and "safe until" in text.lower()
