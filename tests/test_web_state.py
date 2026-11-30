"""Web live view: the guardian/state message (dashboard/web_state.py), the engine that publishes it,
and dashboard/web/serve.py (config.json without secrets, SSE replay, HACCP CSV)."""
from __future__ import annotations

import http.client
import json
import logging
import threading
import time
from pathlib import Path

import jsonschema
import pandas as pd
import pytest

from coldroom import twin_v2
from dashboard import analysis, state, web_state
from dashboard.alert_engine import AlertEngine
from dashboard.web import serve

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "docs" / "schemas" / "state.json").read_text(encoding="utf-8"))
PREFIX = "test/crg-web"
BAND0 = analysis.Band(0.0, {8.0: (2.3, 0.0)}, 15, 16, "test")
COLS = ["timestamp", "T_room", "T_evap", "T_cond", "door_open", "current_A", "compressor_on",
        "mains_ok", "event", "T_out"]
SECRETS = {"TELEGRAM_TOKEN": "123456:SECRET-token-value", "TELEGRAM_CHAT_ID": "987654321",
           "MQTT_USER": "secret-user", "MQTT_PASSWORD": "secret-password"}


def validate(msg: dict) -> None:
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    jsonschema.validate(json.loads(json.dumps(msg, allow_nan=False)), SCHEMA)


@pytest.fixture(scope="module")
def run_df() -> pd.DataFrame:
    """v2 twin: cut at 2.5 h (enough OFF cycles to learn tau), 1 h long, 4 h in all."""
    return twin_v2.simulate("power_cut", onset_h=2.5, cut_h=1.0, hours=4.0, seed=1)


def frame(run_df: pd.DataFrame, hours: float, drop_t_out: bool = False) -> pd.DataFrame:
    rows = run_df[run_df.timestamp <= run_df.timestamp.iloc[0] + pd.Timedelta(hours=hours)][COLS]
    recs = [{**r, "timestamp": pd.Timestamp(r["timestamp"]).strftime("%Y-%m-%dT%H:%M:%S"), "room": "room-1"}
            for r in rows.to_dict("records")]
    if drop_t_out:
        for r in recs:
            r["T_out"] = None
    return state.to_frame(recs)


def build(run_df, hours, band=BAND0, pcm=0.0, drop_t_out=False, **kw) -> dict:
    df = frame(run_df, hours, drop_t_out)
    an = analysis.Analyzer(pcm, maintenance=False, band=band)
    return web_state.build_state(df, an.alerts(df), band=band, pcm_kg=pcm, **kw)


# =============== state message ===============
def test_normal_state_is_schema_valid(run_df) -> None:
    msg = build(run_df, 2.0, with_history=True)
    validate(msg)
    assert msg["status"] == "normal" and msg["headline"] == "Food is safe." and msg["cut"] is None
    assert msg["limits"] == {"band_lo": 2.0, "band_hi": 4.0, "limit": 8.0}
    assert "°C" in msg["detail"] and msg["readings"]["mains_ok"] is True
    h = msg["history"]
    assert len(h["t"]) == len(h["air"]) == len(h["food"]) == len(h["mains"])
    assert 100 <= len(h["t"]) <= 6 * 60 + 1 and h["step_s"] == 60
    assert all(b - a >= 60 for a, b in zip(h["t"], h["t"][1:]))


def test_cut_estimating_then_active_fields(run_df) -> None:
    est = build(run_df, 2.55)
    validate(est)
    assert est["status"] == "alarm" and est["headline"].startswith("Power cut since 02:30")
    assert est["cut"]["state"] == "estimating" and est["cut"]["safe_until"] is None
    act = build(run_df, 2.8)
    validate(act)
    c = act["cut"]
    assert c["state"] == "active" and c["basis"] == "food"
    assert c["cut_start"] == "2026-11-26T02:30:10" and c["pcm_kg"] == 0.0
    # headline = lower end of the tested range; expected = the forecast itself
    assert c["safe_until"] == c["lo_until"] and c["safe_until_min"] == c["lo_min"]
    assert c["expected_min"] - c["lo_min"] == pytest.approx(2.3, abs=0.11)
    assert c["coverage"] == "Covered 15 of 16 test cuts." and c["history_warning"] is None
    assert c["ambient_warning"] is None and c["minutes_left"] > 0
    assert act["alerts"][0]["type"] == "power_cut" and act["alerts"][0]["summary"].startswith("Power cut.")


def test_cut_warnings(run_df) -> None:
    band3 = analysis.Band(3.0, {8.0: (5.0, 1.0)}, 15, 16, "test")
    msg = build(run_df, 2.8, band=band3, pcm=3.0, drop_t_out=True)
    validate(msg)
    c = msg["cut"]
    assert c["pcm_kg"] == 3.0 and c["state"] == "active"
    assert c["coverage"] is None and "Plan for a shorter time" in c["history_warning"]
    assert c["ambient_warning"].startswith("No ambient probe")
    assert msg["readings"]["T_out"] is None


def test_power_back_state(run_df) -> None:
    msg = build(run_df, 3.6)
    validate(msg)
    assert msg["cut"] is None and msg["headline"] == "Power is back. Food is safe."
    assert "food reached" in msg["detail"] and msg["alerts"][0]["type"] == "power_back"


def test_stale_status(run_df) -> None:
    msg = build(run_df, 2.0, age_s=42.0)
    validate(msg)
    assert msg["status"] == "stale" and msg["stale_reason"] == "no_frame"
    assert msg["headline"] == "No reading for 42 s. Check the device."
    assert msg["readings"] is not None           # last values still sent, shown in grey
    assert build(run_df, 2.0, age_s=web_state.STALE_S - 1)["status"] == "normal"


def test_waiting_state() -> None:
    msg = web_state.waiting_state()
    validate(msg)
    assert msg["status"] == "stale" and msg["stale_reason"] == "no_data" and msg["readings"] is None


def test_no_emoji_or_all_caps_in_copy(run_df) -> None:
    for h in (2.0, 2.55, 2.8, 3.6):
        msg = build(run_df, h)
        for text in (msg["headline"], msg["detail"], *(a["summary"] for a in msg["alerts"])):
            assert text.isascii() or set(text) - set(map(chr, range(128))) <= {"°"}
            words = ["".join(c for c in w if c.isalpha()) for w in text.split()]
            assert not any(len(w) > 2 and w.isupper() for w in words)


# =============== engine ===============
def test_engine_publishes_state_at_most_once_per_second(run_df) -> None:
    now = [0.0]
    published: list[tuple[str, str]] = []
    buf = state.Buffer(clock=lambda: now[0])
    engine = AlertEngine(lambda t, p: published.append((t, p)), PREFIX,
                         analysis.Analyzer(maintenance=False, band=BAND0), clock=lambda: now[0], buffer=buf)
    rows = run_df[COLS].to_dict("records")
    for i, row in enumerate(rows[:1100]):              # up to about 03:03, cut included
        msg = {"t": pd.Timestamp(row["timestamp"]).strftime("%Y-%m-%dT%H:%M:%S"),
               **{k: float(row[k]) for k in ("T_room", "T_evap", "T_cond", "current_A", "T_out")},
               "door_open": int(row["door_open"]), "mains_ok": int(row["mains_ok"])}
        msg["current_A"] = max(msg["current_A"], 0.0)
        engine.on_message(f"{PREFIX}/twin/sensors", msg)
        now[0] += 0.25
        if i % 2 == 0:
            engine.step()                             # two steps per second of fake time
    states = [json.loads(p) for t, p in published if t == f"{PREFIX}/guardian/state"]
    assert states and len(states) <= now[0] + 1
    for s in states:
        validate(s)
    assert states[0]["history"] is not None                       # first state carries the trace
    assert any(s["cut"] and s["cut"]["state"] == "active" for s in states)
    n_hist = sum(s["history"] is not None for s in states)
    assert n_hist <= now[0] / web_state.HISTORY_EVERY_S + 2
    # a request adds the history to the next state; no new frame -> idle every 5 s, then stale
    engine.on_message(f"{PREFIX}/guardian/state/request", b"{}")
    now[0] += 1.0
    engine.step()
    last = json.loads(published[-1][1])
    assert last["history"] is not None
    now[0] += web_state.STALE_S + 6
    engine.step()
    assert json.loads(published[-1][1])["status"] == "stale"


# =============== serve.py ===============
def test_config_json_never_contains_secrets(monkeypatch) -> None:
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("MQTT_PREFIX", "coldroom/7ara-test")
    cfg = serve.page_config(env_path=None)
    text = json.dumps(cfg)
    assert set(cfg) == {"mode", "prefix", "broker_urls", "replay_url", "haccp_url", "analyst_url", "replay",
                        "replay_available"}
    assert cfg["prefix"] == "coldroom/7ara-test"
    assert cfg["broker_urls"][0] == "wss://broker.hivemq.com:8884/mqtt"
    for v in SECRETS.values():
        assert v not in text
    app = serve.App(live=False)
    srv = serve.make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
        conn.request("GET", "/config.json")
        body = conn.getresponse().read().decode()
        assert json.loads(body)["mode"] == "live"
        for v in SECRETS.values():
            assert v not in body
        conn.request("GET", "/serve.py")
        assert conn.getresponse().status == 404           # the server code is not served
        conn.request("GET", "/app.js")
        r = conn.getresponse()
        r.read()
        assert r.status == 200 and r.getheader("Content-Type").startswith("text/javascript")
    finally:
        srv.shutdown()
        app.close()


def test_default_prefix_warning_and_replay_available(monkeypatch) -> None:
    """The public default prefix is flagged loudly; a private one is not. The page learns whether
    this server can play a recorded run (to switch to it when the broker is blocked)."""
    from dashboard.mqtt_feed import DEFAULT_PREFIX
    warn = serve.default_prefix_warning(DEFAULT_PREFIX)
    assert warn and "public default" in warn and "secrets.token_hex" in warn
    assert serve.default_prefix_warning("coldroom/7ara-3f9c1a2b") is None
    monkeypatch.setenv("MQTT_PREFIX", "coldroom/7ara-test")
    assert serve.page_config(env_path=None)["replay_available"] is False
    assert serve.page_config(env_path=None, replay_available=True)["replay_available"] is True
    assert serve.page_config({"file": "x.csv", "speed": 60.0}, env_path=None)["replay_available"] is True


def test_client_disconnect_is_not_an_error(caplog) -> None:
    """A page that goes away mid-request is logged at debug level, without a traceback."""
    app = serve.App(live=False)
    srv = serve.make_server(app, port=0)
    try:
        caplog.set_level(logging.DEBUG, logger="serve")
        try:
            raise ConnectionResetError("client closed")
        except ConnectionResetError:
            srv.handle_error(None, ("127.0.0.1", 50000))
        assert any("went away" in r.getMessage() and r.levelno == logging.DEBUG for r in caplog.records)
        assert not any(r.exc_info for r in caplog.records)
    finally:
        srv.server_close()
        app.close()


@pytest.fixture()
def replay_csv(tmp_path, run_df) -> Path:
    p = tmp_path / "power_cut_test.csv"
    run_df.to_csv(p, index=False)
    return p


def fast_replay(path, hub, **kw):
    """Replay on a fake clock: sleeping advances time at once (tests do not wait)."""
    now = [0.0]

    def sleep(s: float) -> None:
        now[0] += s
    return serve.Replay(path, hub, clock=lambda: now[0], sleep=sleep,
                        analyzer=analysis.Analyzer(0.0, maintenance=False, band=BAND0), **kw)


def test_replay_produces_frames(replay_csv) -> None:
    hub = serve.Hub()
    got: list[tuple[str, str]] = []
    q = hub.join()
    rp = fast_replay(replay_csv, hub, speed=60.0)
    assert rp.start_h == pytest.approx(2.0, abs=0.01)     # 30 min before the cut at 2.5 h
    rp.start()
    deadline = time.monotonic() + 120
    while not rp.ended and time.monotonic() < deadline:
        time.sleep(0.2)
    rp.stop()
    while not q.empty():
        got.append(q.get())
    assert rp.ended
    states = [json.loads(d) for e, d in got if e == "state"]
    alerts = [json.loads(d) for e, d in got if e == "alert"]
    assert len(states) > 50
    for s in states[:: max(1, len(states) // 20)]:
        validate(s)
    assert states[0]["history"] is not None and states[0]["source"] == "replay"
    assert states[0]["replay"]["file"] == "power_cut_test.csv"
    assert any(s["cut"] and s["cut"]["state"] == "active" for s in states)
    assert {"power_cut", "power_back"} <= {a["type"] for a in alerts}
    assert states[-1]["replay"]["ended"] is True
    csv = serve.haccp_csv(*rp.frame_and_alerts())
    assert csv.startswith("day,") and "\r" not in csv


def test_replay_over_sse_and_haccp(replay_csv) -> None:
    app = serve.App(replay_csv, speed=60.0, live=False, replay_factory=fast_replay)
    srv = serve.make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("GET", "/config.json")
        cfg = json.loads(conn.getresponse().read())
        assert cfg["mode"] == "replay" and cfg["replay"]["file"] == "power_cut_test.csv"
        sse = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        sse.request("GET", "/replay/events")
        resp = sse.getresponse()
        assert resp.status == 200 and resp.getheader("Content-Type") == "text/event-stream"
        states = 0
        while states < 5:
            line = resp.fp.readline().decode()
            if line.startswith("event: state"):
                data = json.loads(resp.fp.readline().decode()[len("data: "):])
                validate(data)
                states += 1
        sse.close()
        deadline = time.monotonic() + 120
        while not app.replay.ended and time.monotonic() < deadline:
            time.sleep(0.2)
        conn.request("GET", "/haccp.csv")
        r = conn.getresponse()
        body = r.read().decode()
        assert r.status == 200 and body.startswith("day,") and "power_cuts" in body
    finally:
        srv.shutdown()
        app.close()
