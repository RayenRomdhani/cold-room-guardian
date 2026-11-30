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
#: Band like the headline no-PCM row of results/table_safetime.csv (fixed here: tests must not
#: depend on a run_all output that is being regenerated).
BAND0 = analysis.Band(0.0, {8.0: (2.3, 0.0)}, 15, 16, "test")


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
    """power_cut alert from alerts_for + with_product: food safe time, the EMPIRICAL band, air apart."""
    an = analysis.Analyzer(m_ice=0.0, maintenance=False, band=BAND0)
    got = an.alerts(cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=15)])
    cut = next(a for a in got if a.type == "power_cut")
    jsonschema.validate(cut.to_dict(), ALERT_SCHEMA)
    lo, hi = BAND0.margins[8.0]
    assert cut.safe_time_lo_min == pytest.approx(cut.safe_time_min - lo, abs=0.11)
    assert cut.safe_time_hi_min == pytest.approx(cut.safe_time_min + hi, abs=0.11)
    assert cut.air_safe_time_min is not None and cut.safe_time_min != cut.air_safe_time_min
    assert an.error is None


def test_no_margins_means_no_band(cut_df: pd.DataFrame, cut_start: pd.Timestamp) -> None:
    """Without validated margins: no band at all (never the parameter band); band flag 'none' (M3)."""
    an = analysis.Analyzer(m_ice=0.0, maintenance=False, band=analysis.Band(0.0))
    got = an.alerts(cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=15)])
    cut = next(a for a in got if a.type == "power_cut")
    assert cut.safe_time_min is not None and cut.safe_time_lo_min is None and cut.safe_time_hi_min is None
    live = cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=10)]
    t_cut = (cut_start - live.timestamp.iloc[0]).total_seconds()
    assert analysis.product_forecaster(0.0)(live, t_cut)["band"] == "none"
    with_m = analysis.product_forecaster(0.0, margins=BAND0.margins)(live, t_cut)
    assert with_m["band"] == "empirical"


def test_countdown_estimating_then_active(cut_df: pd.DataFrame, cut_start: pd.Timestamp) -> None:
    """Before the window: estimating; after it: safe until the LOWER end, the forecast as 'expected'."""
    an = analysis.Analyzer(m_ice=0.0, maintenance=False, band=BAND0)
    early = cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=5)]
    cd = state.countdown(early, an.alerts(early))
    assert cd.state == "estimating" and cd.cut_start == cut_start
    assert cd.ready_at == cut_start + pd.Timedelta(minutes=SafeTimeConfig().window_min)
    late = cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=20)]
    al = an.alerts(late)
    cd = state.countdown(late, al)
    pc = next(a for a in al if a.type == "power_cut")
    assert cd.state == "active" and cd.basis == "food" and cd.ambient_probe
    assert cd.safe_until == cut_start + pd.Timedelta(minutes=pc.safe_time_lo_min) == cd.lo_until
    assert cd.expected_until == cut_start + pd.Timedelta(minutes=pc.safe_time_min)
    assert cd.lo_until < cd.expected_until <= cd.hi_until
    assert cd.minutes_left == pytest.approx(pc.safe_time_lo_min - 20.0, abs=0.2)
    text = state.describe_countdown(cd, BAND0.label())
    assert "expected" in text and "covered 15/16 test cuts" in text
    assert state.countdown(cut_df, an.alerts(cut_df)) is None          # power is back
    no_probe = late.drop(columns=["T_out"])
    assert not state.countdown(no_probe, an.alerts(no_probe)).ambient_probe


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
                         analysis.Analyzer(maintenance=False), publish_state=False)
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
    assert "Cold-Room Guardian" in text and "safe until" in text.lower() and "expected" in text
    label = analysis.load_margins(0.0).label()
    assert label in text


# =============== fix round 1 ===============
SAFETIME_COLUMNS = ["role", "twin", "ambient", "case", "target", "limit_C", "n_valid", "n_total",
                    "MAE_min", "emp_band_coverage", "margin_lo_min", "margin_hi_min"]


def _write_table(folder: Path) -> None:
    """Minimal results/table_safetime.csv: headline rows plus rows that must be ignored."""
    rows = [
        ["headline", "v2", "probe", "no_pcm", "product", 8, 16, 16, 1.6, 0.9375, 2.3, 0.0],
        ["headline", "v2", "probe", "pcm_3kg", "product", 8, 16, 16, 3.4, 0.9375, 5.86, 0.0],
        ["legacy air estimate Mc (comparison)", "v2", "probe", "no_pcm", "air", 8, 16, 16, 6.3, None, None, None],
        ["sensitivity: no ambient probe, T_out = 25 C assumed", "v2", "fallback 25 C", "no_pcm",
         "product", 8, 16, 16, 29.8, 0.0, 9.9, 9.9],
        ["sensitivity: no ambient probe, T_out = 25 C assumed", "v2", "fallback 25 C", "pcm_6kg",
         "product", 8, 16, 16, 51.0, 0.0, 9.9, 9.9],
    ]
    pd.DataFrame(rows, columns=SAFETIME_COLUMNS).to_csv(folder / "table_safetime.csv", index=False)


def test_load_margins_from_table(tmp_path: Path) -> None:
    """Headline probe/product rows only; coverage = share x n; other loads or no file: not validated."""
    _write_table(tmp_path)
    band = analysis.load_margins(0.0, tmp_path)
    assert band.margins == {8.0: (2.3, 0.0)} and (band.covered, band.n) == (15, 16)
    assert band.label() == "covered 15/16 test cuts" and band.source == "table_safetime.csv"
    assert analysis.load_margins(3.0, tmp_path).margins[8.0] == (5.86, 0.0)
    two = analysis.load_margins(2.0, tmp_path)
    assert not two.validated and two.label() == "range not validated for 2 kg"
    assert not analysis.load_margins(6.0, tmp_path).validated           # no headline row
    assert not analysis.load_margins(0.0, tmp_path / "missing").validated
    analysis.fallback_mae_range.cache_clear()
    assert analysis.fallback_mae_range(tmp_path) == (29.8, 51.0)


def test_load_margins_prefers_json(tmp_path: Path) -> None:
    """results/safetime_margins.json wins over the table when both exist."""
    _write_table(tmp_path)
    (tmp_path / "safetime_margins.json").write_text(json.dumps({
        "description": "test", "source": "test", "no_pcm": {"pcm_kg": 0.0, "8": {
        "margin_lo_min": 4.0, "margin_hi_min": 1.0, "coverage": 0.875, "n": 16}, "4": {
        "margin_lo_min": 0.5, "margin_hi_min": 0.2, "coverage": 0.9, "n": 16}}}), encoding="utf-8")
    band = analysis.load_margins(0.0, tmp_path)
    assert band.source == "safetime_margins.json"
    assert band.margins == {8.0: (4.0, 1.0), 4.0: (0.5, 0.2)} and band.label() == "covered 14/16 test cuts"
    assert analysis.load_margins(3.0, tmp_path).source == "table_safetime.csv"   # not in the json


def test_real_results_margins_when_present() -> None:
    """The run_all table, when generated, gives a validated band for 0, 3 and 6 kg."""
    if not (ROOT / "results" / "table_safetime.csv").exists():
        pytest.skip("results/table_safetime.csv not generated")
    has_json = (ROOT / "results" / "safetime_margins.json").exists()
    for kg in (0.0, 3.0, 6.0):
        band = analysis.load_margins(kg)
        assert band.validated and band.n, kg
        assert band.source == ("safetime_margins.json" if has_json else "table_safetime.csv"), kg


def test_air_tau_is_injected_with_ice(cut_df: pd.DataFrame, cut_start: pd.Timestamp) -> None:
    """C2: with ice and no injected tau the air forecast has no tau (it would count the ice twice)."""
    live = cut_df[cut_df.timestamp <= cut_start + pd.Timedelta(minutes=10)]
    t_cut = (cut_start - live.timestamp.iloc[0]).total_seconds()
    assert calerts.cut_forecast(live, t_cut, 3.0)["status"] == "no_tau"
    assert calerts.cut_forecast(live, t_cut, 0.0)["status"] == "ok"        # old behaviour without ice
    tau = {"tau": 11000.0, "se": 60.0}
    got = calerts.air_forecaster(3.0, tau_info=tau)(live, t_cut)
    assert got["status"] == "ok" and got["Mc_min"] > 0


def test_ice_packs_use_the_commissioning_tau() -> None:
    """3 kg with only 1 h of history (too short to learn tau): the commissioning tau gives a food time."""
    df = twin_v2.simulate("power_cut", pcm_kg=3.0, onset_h=1.0, cut_h=1.0, hours=2.5, seed=1)
    start = df.timestamp[df.mains_ok.diff() == -1].iloc[0]
    an = analysis.Analyzer(m_ice=3.0, maintenance=False, band=analysis.Band(3.0))
    assert an.tau_info is not None and an.tau_info["source"] == "cycles"
    cut = next(a for a in an.alerts(df[df.timestamp <= start + pd.Timedelta(minutes=15)])
               if a.type == "power_cut")
    assert cut.safe_time_min is not None and cut.air_safe_time_min is not None


def test_detector_keeps_the_first_event_per_rule() -> None:
    """M1: one maintenance hint per rule per recording."""
    csv = ROOT / "data" / "generated" / "refrigerant_leak.csv"
    if not csv.exists():
        pytest.skip("data/generated not generated")
    ev = analysis.Detector().events(pd.read_csv(csv, parse_dates=["timestamp"]))
    rules = [r for r, _ in ev]
    assert rules and len(rules) == len(set(rules))


def _alert(kind: str, time: str, message: str, cut_start: str | None = None) -> calerts.Alert:
    base = json.loads((EXAMPLES / "alert_power_cut.json").read_text(encoding="utf-8"))
    base.update(type=kind, time=time, id=f"room-1-{kind}-{time}", message=message, cut_start=cut_start)
    return state.alert_from_payload(base)


def test_received_record_replaces_the_computed_one() -> None:
    """I1: same id -> the engine's record wins in the merged list, the sent list and the countdown."""
    mine = _alert("power_cut", "2026-11-26T12:10:30", "computed", "2026-11-26T12:00:30")
    theirs = _alert("power_cut", "2026-11-26T12:10:30", "received", "2026-11-26T12:00:30")
    other = _alert("door_alarm", "2026-11-26T11:00:00", "door")
    merged = state.merge_alerts([other, mine], [theirs])
    assert [a.message for a in merged] == ["door", "received"]
    sent = [other, mine]
    state.replace_by_id(sent, [theirs])
    assert [a.message for a in sent] == ["door", "received"]
    rows = [data_payload((pd.Timestamp("2026-11-26T12:00:00") + pd.Timedelta(seconds=10 * i))
                         .strftime("%Y-%m-%dT%H:%M:%S"), mains=0 if i >= 3 else 1) for i in range(70)]
    df = state.to_frame([state.row_from_payload("data", r) for r in rows])
    assert state.countdown(df, merged).message == "received"


class FakePaho:
    """paho client stand-in: records calls, never touches the network."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("on_"):
            raise AttributeError(name)
        return lambda *a, **k: self.calls.append(name)


class _RC:
    is_failure = False


def test_unreachable_broker_is_reported_after_10_s() -> None:
    """I2: no connection for 10 s -> unreachable (red line on screen); a connection clears it."""
    from dashboard.mqtt_feed import BrokerSettings, MqttFeed
    now = [100.0]
    client = FakePaho()
    feed = MqttFeed(BrokerSettings("broker.invalid"), ["t"], lambda t, p: None, client=client,
                    clock=lambda: now[0]).start()
    assert "connect_async" in client.calls and "loop_start" in client.calls
    now[0] += 5.0
    client.on_connect_fail(client, None)
    assert feed.last_error == "connection failed" and not feed.unreachable()
    now[0] += 5.0
    assert feed.unreachable()
    client.on_connect(client, None, None, _RC(), None)
    assert feed.connected and not feed.unreachable() and "subscribe" in client.calls
    client.on_disconnect(client, None, None, "lost", None)
    now[0] += 9.0
    assert not feed.unreachable()
    now[0] += 1.0
    assert feed.unreachable()


def test_tracebacks_are_redacted(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    """I3: an exception whose URL holds the token is logged (and printed by the hooks) redacted."""
    log = logging.getLogger("test_redact")
    flt = telegram_bot.RedactFilter(FAKE_TOKEN)
    caplog.handler.addFilter(flt)
    try:
        with caplog.at_level(logging.INFO):
            try:
                raise requests.ConnectionError(f"Max retries exceeded with url: /bot{FAKE_TOKEN}/getUpdates")
            except requests.ConnectionError:
                log.exception("poll failed")
    finally:
        caplog.handler.removeFilter(flt)
    assert FAKE_TOKEN not in caplog.text and "<TOKEN>" in caplog.text and "ConnectionError" in caplog.text
    import sys
    old = sys.excepthook, threading.excepthook
    try:
        telegram_bot.install_excepthooks(FAKE_TOKEN)
        try:
            raise RuntimeError(f"https://api.telegram.org/bot{FAKE_TOKEN}/sendMessage")
        except RuntimeError as exc:
            sys.excepthook(type(exc), exc, exc.__traceback__)
        th = threading.Thread(target=lambda: (_ for _ in ()).throw(ValueError(f"x {FAKE_TOKEN}")))
        th.start()
        th.join()
    finally:
        sys.excepthook, threading.excepthook = old
    err = capsys.readouterr().err
    assert FAKE_TOKEN not in err and err.count("<TOKEN>") == 2


def test_poll_thread_survives_unexpected_errors() -> None:
    """I3: an exception inside getUpdates does not end poll_forever."""
    class Boom(FakeSession):
        def get(self, url, params=None, timeout=None):
            self.calls.append(("get", url, params or {}))
            raise KeyError("unexpected")

    session = Boom()
    tg = telegram_bot.Telegram(FAKE_TOKEN, "42", session=session)
    tg.get_updates = lambda offset: (_ for _ in ()).throw(RuntimeError("boom"))
    bot = telegram_bot.Bot(tg)
    stop = threading.Event()
    th = threading.Thread(target=bot.poll_forever, args=(stop,), daemon=True)
    th.start()
    time_limit = threading.Event()
    time_limit.wait(1.5)
    assert th.is_alive()
    stop.set()
    th.join(5)
    assert not th.is_alive()
    assert telegram_bot.Telegram(FAKE_TOKEN, "42", session=Boom()).get_updates(None) is None


def test_power_cut_message_gives_the_lower_end_and_coverage() -> None:
    """C1 in Telegram: 'plan for' the lower end, with the measured coverage."""
    a = state.alert_from_payload(json.loads((EXAMPLES / "alert_power_cut.json").read_text(encoding="utf-8")))
    text = telegram_bot.format_alert(a, BAND0)
    assert "plan for 14:20" in text and "covered 15/16 test cuts" in text and a.message in text


# =============== fix round 2: history shorter than the tested cuts ===============
BAND6 = analysis.Band(6.0, {8.0: (8.1, 0.0)}, 11, 16, "test")


def test_tested_history_comes_from_the_sweep_settings() -> None:
    """N = EVALUATION.safetime_onset_h: the sweep starts every test cut at onset + offset (>= 0)."""
    from coldroom.config import EVALUATION
    assert analysis.TESTED_HISTORY_H == EVALUATION.safetime_onset_h


def test_short_history_with_ice_replaces_the_coverage_label() -> None:
    """With ice packs and less history than the tested cuts: amber warning instead of the coverage."""
    n = analysis.TESTED_HISTORY_H
    label, warning = BAND6.range_texts(1.0)
    assert label is None
    assert warning == (f"Range tested after ≥{n:g} h of normal running; only 1.0 h available. "
                       "Plan for a shorter time.")
    assert BAND6.range_texts(n) == ("covered 11/16 test cuts", None)
    assert BAND0.range_texts(1.0) == ("covered 15/16 test cuts", None)          # never at 0 kg
    assert analysis.Band(2.0).range_texts(1.0) == ("range not validated for 2 kg", None)


def test_short_history_warning_in_countdown_and_status() -> None:
    """6 kg after 1 h: countdown history_h, describe_countdown and the bot's /status carry the warning."""
    df = twin_v2.simulate("power_cut", pcm_kg=6.0, onset_h=1.0, cut_h=1.0, hours=2.5, seed=1)
    start = df.timestamp[df.mains_ok.diff() == -1].iloc[0]
    live = df[df.timestamp <= start + pd.Timedelta(minutes=15)]
    an = analysis.Analyzer(m_ice=6.0, maintenance=False, band=BAND6)
    cd = state.countdown(live, an.alerts(live))
    assert cd.state == "active" and cd.history_h == pytest.approx(1.0, abs=0.01)
    label, warning = BAND6.range_texts(cd.history_h)
    text = state.describe_countdown(cd, label, warning)
    assert "only 1.0 h available" in text and "covered" not in text
    bot = telegram_bot.Bot(telegram_bot.Telegram(FAKE_TOKEN, "42", session=FakeSession()),
                           analyzer=an, band=BAND6)
    for row in live.to_dict("records"):
        bot.on_message(f"{PREFIX}/twin/sensors", sensors_payload(row), PREFIX)
    bot.step()
    status = telegram_bot.format_status(bot.buffer.snapshot(), bot.alerts, bot.current_band())
    assert "only 1.0 h available" in status and "Plan for a shorter time." in status


def test_bot_uses_the_engines_ice_load() -> None:
    """The engine announces pcm_kg in its records; the bot's label follows it, else its own --pcm."""
    bot = telegram_bot.Bot(telegram_bot.Telegram(None, None, session=FakeSession()), band=BAND0)
    assert bot.current_band() is BAND0
    payload = json.loads((EXAMPLES / "alert_power_cut.json").read_text(encoding="utf-8"))
    bot.on_message(f"{PREFIX}/guardian/alerts", {**payload, "pcm_kg": 3.0}, PREFIX)
    assert bot.current_band().m_ice == 3.0


def test_engine_records_announce_the_ice_load(cut_df: pd.DataFrame) -> None:
    """Published records carry pcm_kg (extra field, still schema-valid)."""
    published: list[str] = []
    engine = AlertEngine(lambda t, p: published.append(p), PREFIX,
                         analysis.Analyzer(maintenance=False, band=BAND0), publish_state=False)
    for row in cut_df.to_dict("records"):
        engine.on_message(f"{PREFIX}/twin/sensors", sensors_payload(row))
    engine.step()
    recs = [json.loads(p) for p in published]
    assert recs and all(r["pcm_kg"] == 0.0 for r in recs)
    for r in recs:
        jsonschema.validate(r, ALERT_SCHEMA)


# =============== setup helpers (--chat-id, --test) ===============
class UpdatesSession(FakeSession):
    """getUpdates answers with fixed updates."""

    def __init__(self, result: list[dict], fail: bool = False) -> None:
        super().__init__(fail)
        self.result = result

    def get(self, url, params=None, timeout=None):
        self.calls.append(("get", url, params or {}))
        if self.fail:
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}")
        return FakeResponse({"ok": True, "result": self.result})


def test_chat_id_helper_prints_ids_without_the_token(capsys: pytest.CaptureFixture[str],
                                                     caplog: pytest.LogCaptureFixture) -> None:
    """--chat-id: one line per chat that messaged the bot; the token never appears."""
    upd = [{"update_id": 1, "message": {"chat": {"id": 987654321, "type": "private", "first_name": "Owner"}}},
           {"update_id": 2, "message": {"chat": {"id": 987654321, "type": "private", "first_name": "Owner"}}},
           {"update_id": 3, "message": {"chat": {"id": -100123, "type": "group", "title": "Shop"}}}]
    session = UpdatesSession(upd)
    assert telegram_bot.cmd_chat_id(telegram_bot.Telegram(FAKE_TOKEN, None, session=session)) == 0
    out = capsys.readouterr().out
    assert out.count("Chat id: 987654321") == 1 and "Chat id: -100123  (group, Shop)" in out
    assert "TELEGRAM_CHAT_ID=" in out and FAKE_TOKEN not in out
    (kind, url, params), = session.calls
    assert kind == "get" and url.endswith("/getUpdates") and "offset" not in params
    assert telegram_bot.cmd_chat_id(telegram_bot.Telegram(FAKE_TOKEN, None, session=UpdatesSession([]))) == 1
    assert "No chat yet" in capsys.readouterr().out
    caplog.handler.addFilter(telegram_bot.RedactFilter(FAKE_TOKEN))
    with caplog.at_level(logging.INFO):
        assert telegram_bot.cmd_chat_id(
            telegram_bot.Telegram(FAKE_TOKEN, None, session=UpdatesSession([], fail=True))) == 1
    assert FAKE_TOKEN not in caplog.text + capsys.readouterr().out
    none = FakeSession()
    assert telegram_bot.cmd_chat_id(telegram_bot.Telegram(None, None, session=none)) == 1
    assert none.calls == [] and "TELEGRAM_TOKEN is missing" in capsys.readouterr().out


def test_test_helper_sends_the_brief_message(capsys: pytest.CaptureFixture[str]) -> None:
    """--test: sendMessage with the brief's test text to the chat id; nothing sent without a token."""
    session = FakeSession()
    assert telegram_bot.cmd_test(telegram_bot.Telegram(FAKE_TOKEN, "42", session=session)) == 0
    (kind, url, data), = session.calls
    assert url.endswith("/sendMessage") and data == {"chat_id": "42", "text": telegram_bot.TEST_MESSAGE}
    assert "sent" in capsys.readouterr().out
    none = FakeSession()
    assert telegram_bot.cmd_test(telegram_bot.Telegram(None, "42", session=none)) == 1
    out = capsys.readouterr().out
    assert none.calls == [] and "DRY RUN" in out and "Not sent" in out
    assert telegram_bot.cmd_test(telegram_bot.Telegram(FAKE_TOKEN, "42", session=FakeSession(fail=True))) == 1
    assert FAKE_TOKEN not in capsys.readouterr().out


def test_helper_flags_read_the_token_from_dotenv_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    """main(--chat-id / --test) with an empty .env: no network call, exit code 1, token from env ignored."""
    import sys
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)          # main() installs hooks
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setenv("TELEGRAM_TOKEN", FAKE_TOKEN)
    env = tmp_path / ".env"
    env.write_text("TELEGRAM_TOKEN=\nTELEGRAM_CHAT_ID=\n", encoding="utf-8")
    called = []
    monkeypatch.setattr(telegram_bot.requests, "Session", lambda: called.append(1) or FakeSession())
    assert telegram_bot.main(["--chat-id", "--env", str(env)]) == 1
    assert telegram_bot.main(["--test", "--env", str(env)]) == 1
    assert FAKE_TOKEN not in capsys.readouterr().out
    with pytest.raises(SystemExit):
        telegram_bot.parse_args(["--chat-id", "--test"])
