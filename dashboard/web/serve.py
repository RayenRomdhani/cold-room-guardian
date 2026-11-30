"""Serve the web live view on http://localhost:8600 (standard library HTTP server).

Routes:

* ``/`` and the static files of this folder (index.html, app.css, app.js, fonts/, vendor/);
* ``/config.json``: broker WebSocket URLs and topic prefix for the page, read from the environment
  then ``.env`` (``MQTT_PREFIX``, optional ``MQTT_WS_URL``). Only these public settings: never the
  Telegram token, chat id or MQTT password;
* ``/haccp.csv``: the HACCP daily log (:func:`coldroom.haccp.daily_log`) of the data received so
  far (live: ``guardian/data`` / ``twin/sensors`` and the engine's ``guardian/alerts``; replay:
  the replayed rows and the alerts the replay engine raised, de-duplicated);
* ``/replay/events``: Server-Sent Events for the replay mode. A replay runs the same
  :class:`dashboard.alert_engine.AlertEngine` in-process on a CSV file and streams its
  ``guardian/state`` and ``guardian/alerts`` messages (events ``state`` and ``alert``). It starts
  when the first page connects. The page uses it with ``?source=replay``, or by default when the
  server runs with ``--replay``. This is the fallback when the broker cannot be reached on stage.

Run from the project root::

    python dashboard/web/serve.py                                      # live view (MQTT)
    python dashboard/web/serve.py --replay data/generated/power_cut.csv --speed 60
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB = Path(__file__).resolve().parent
ROOT = WEB.parents[1]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import pandas as pd  # noqa: E402

from coldroom import haccp  # noqa: E402
from coldroom.alerts import Deduplicator  # noqa: E402
from dashboard import state  # noqa: E402
from dashboard.alert_engine import AlertEngine  # noqa: E402
from dashboard.analysis import CASES, Analyzer  # noqa: E402
from dashboard.mqtt_feed import DEFAULT_PREFIX, broker_settings  # noqa: E402

LOG = logging.getLogger("serve")
PORT = 8600
#: Public HiveMQ broker over WebSockets: TLS port 8884 first, plain port 8000 as fallback
#: (ports from the broker's page, mqtt-dashboard.com, checked 30 Nov 2026).
HIVEMQ_WS = ("wss://broker.hivemq.com:8884/mqtt", "ws://broker.hivemq.com:8000/mqtt")
ANALYST_URL = "http://localhost:8501"
DEFAULT_REPLAY = ROOT / "data" / "generated" / "power_cut.csv"
REPLAY_PREFIX = "replay"
#: Choice: a replay starts 30 simulated minutes before the first power cut (the rows before
#: are loaded at once so the forecast has its history and the trace its 6 h).
LEAD_H = 0.5
SSE_KEEPALIVE_S = 15.0
_FIELDS = ("T_room", "T_evap", "T_cond", "door_open", "current_A", "compressor_on", "mains_ok")


# =============== config ===============
def page_config(replay: dict | None = None, env_path: Path | None = ROOT / ".env",
                replay_available: bool = False) -> dict:
    """``/config.json``: public settings only (broker URLs, prefix, links, replay info).

    ``replay_available``: this server can play a recorded run (``--replay`` or the default file),
    so the page may switch to it by itself when the broker stays unreachable.
    """
    env = broker_settings(env_path)
    ws = os.getenv("MQTT_WS_URL")
    urls = [u.strip() for u in ws.split(",") if u.strip()] if ws else list(HIVEMQ_WS)
    return {"mode": "replay" if replay else "live", "prefix": env.prefix, "broker_urls": urls,
            "replay_url": "replay/events", "haccp_url": "haccp.csv",
            "analyst_url": os.getenv("ANALYST_URL") or ANALYST_URL, "replay": replay,
            "replay_available": bool(replay or replay_available)}


def default_prefix_warning(prefix: str) -> str | None:
    """Loud warning text when the topic prefix is the public default (anyone can publish on it)."""
    if prefix != DEFAULT_PREFIX:
        return None
    return ("\n" + "!" * 78 + "\n"
            f"  MQTT_PREFIX is the public default '{DEFAULT_PREFIX}'. Anyone on the public broker can\n"
            "  publish a fake guardian/state on it and the page will show it. Before the pitch,\n"
            "  set a private prefix in .env (see dashboard/README.md, section 1):\n"
            "    python -c \"import secrets; print('coldroom/7ara-' + secrets.token_hex(4))\"\n"
            + "!" * 78)


# =============== SSE hub ===============
class Hub:
    """Fan-out of server-sent events to the connected pages (thread-safe)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: list[queue.Queue] = []
        self.last_state: str | None = None
        self.alerts: dict[str, str] = {}
        self.on_join: Callable[[], None] | None = None

    def publish(self, event: str, data: str) -> None:
        with self._lock:
            if event == "state":
                self.last_state = data
            elif event == "alert":
                rec = json.loads(data)
                self.alerts[rec["id"]] = data
            for q in self._clients:
                q.put((event, data))

    def join(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            for data in self.alerts.values():
                q.put(("alert", data))
            if self.last_state is not None:
                q.put(("state", self.last_state))
            self._clients.append(q)
        if self.on_join:
            self.on_join()
        return q

    def leave(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    @property
    def n_clients(self) -> int:
        with self._lock:
            return len(self._clients)


# =============== replay ===============
def replay_rows(path: Path) -> pd.DataFrame:
    """Rows of a CSV file in the common format (unknown columns ignored, T_out kept if present)."""
    df = pd.read_csv(path)
    missing = [c for c in ("timestamp", *_FIELDS) if c not in df.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {', '.join(missing)}")
    df["timestamp"] = pd.to_datetime(df["timestamp"], format="ISO8601")
    return df.sort_values("timestamp").reset_index(drop=True)


def default_start_h(df: pd.DataFrame, lead_h: float = LEAD_H) -> float:
    """Hours from the first row to ``lead_h`` before the first power cut (0 without a cut)."""
    off = df.index[df["mains_ok"].astype(int) == 0]
    if not len(off):
        return 0.0
    cut_h = (df["timestamp"].iloc[off[0]] - df["timestamp"].iloc[0]).total_seconds() / 3600.0
    return max(0.0, cut_h - lead_h)


def pcm_from_name(path: Path) -> float:
    """kg of ice of a scenario file named after a tested load (pcm_3kg, pcm_6kg), else 0."""
    m = re.search(r"pcm_(\d+(?:\.\d+)?)kg", path.name)
    return float(m.group(1)) if m and float(m.group(1)) in CASES else 0.0


def payload(row: dict) -> dict:
    """``guardian/data`` message of one CSV row."""
    msg = {"room": state.ROOM_DEFAULT, "timestamp": pd.Timestamp(row["timestamp"]).strftime("%Y-%m-%dT%H:%M:%S"),
           "event": row.get("event") if isinstance(row.get("event"), str) else ""}
    for k in _FIELDS:
        v = float(row[k])
        msg[k] = int(v) if k in ("door_open", "compressor_on", "mains_ok") else v
    if "T_out" in row and pd.notna(row["T_out"]):
        msg["T_out"] = float(row["T_out"])
    return msg


class Replay:
    """Plays a CSV file through an in-process :class:`AlertEngine` into a :class:`Hub`."""

    def __init__(self, path: Path, hub: Hub, speed: float = 60.0, start_h: float | None = None,
                 pcm: float | None = None, maintenance: bool = False,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 analyzer: Analyzer | None = None) -> None:
        self.path, self.hub, self.speed = Path(path), hub, float(speed)
        self.df = replay_rows(self.path)
        self.start_h = default_start_h(self.df) if start_h is None else float(start_h)
        self.pcm = pcm_from_name(self.path) if pcm is None else float(pcm)
        self.clock, self.sleep = clock, sleep
        self.analyzer = analyzer or Analyzer(self.pcm, maintenance=maintenance)
        self.engine = AlertEngine(self._publish, REPLAY_PREFIX, self.analyzer, clock=clock)
        self.engine.source = "replay"
        self.ended = False
        self.started = threading.Event()
        self.stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.alerts: list[dict] = []

    @property
    def info(self) -> dict:
        return {"file": self.path.name, "speed": self.speed, "start_h": round(self.start_h, 2),
                "pcm_kg": self.pcm, "ended": self.ended}

    def _publish(self, topic: str, data: str) -> bool:
        if topic.endswith("/guardian/state"):
            msg = json.loads(data)
            msg["replay"] = self.info
            self.hub.publish("state", json.dumps(msg, ensure_ascii=False))
        elif topic.endswith("/guardian/alerts"):
            self.alerts.append(json.loads(data))
            self.hub.publish("alert", data)
        return True

    def frames(self) -> Iterator[tuple[float, dict]]:
        """``(simulated seconds after the start point, message)``; rows before it get a negative time."""
        t = self.df["timestamp"]
        t_start = t.iloc[0] + pd.Timedelta(hours=self.start_h)
        rel = (t - t_start).dt.total_seconds().to_numpy()
        for r, row in zip(rel, self.df.to_dict("records")):
            yield float(r), payload(row)

    def run(self) -> None:
        """Play the file (blocking): preload, then paced frames, one engine step per real second."""
        topic = f"{REPLAY_PREFIX}/guardian/data"
        self.started.set()
        t0 = None
        last_step = -float("inf")
        for rel, msg in self.frames():
            if self.stop_event.is_set():
                return
            if rel < 0:
                self.engine.on_message(topic, msg)
                continue
            if t0 is None:
                self.engine.request_history()
                self.engine.step()
                t0, last_step = self.clock(), self.clock()
            wait = t0 + rel / self.speed - self.clock()
            if wait > 0:
                self.sleep(wait)
            self.engine.on_message(topic, msg)
            if self.clock() - last_step >= 1.0:
                self.engine.step()
                last_step = self.clock()
        self.engine.request_history()
        self.engine.step()
        self.ended = True
        LOG.info("replay of %s ended", self.path.name)
        while not self.stop_event.is_set():       # keep the final state fresh on the page
            if self.engine.last_state is not None:
                msg = dict(self.engine.last_state, replay=self.info, age_s=0.0)
                self.hub.publish("state", json.dumps(msg, ensure_ascii=False))
            self.stop_event.wait(5.0)

    def start(self) -> None:
        """Start :meth:`run` in a background thread (once)."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._safe_run, name="replay", daemon=True)
            self._thread.start()

    def _safe_run(self) -> None:
        try:
            self.run()
        except Exception:     # noqa: BLE001 - keep the server up on stage
            LOG.exception("replay failed")

    def stop(self) -> None:
        self.stop_event.set()

    def frame_and_alerts(self) -> tuple[pd.DataFrame, list]:
        snap = self.engine.buffer.snapshot()
        recs = [a for a in (state.alert_from_payload(r) for r in self.alerts) if a is not None]
        return state.to_frame(snap.rows), recs


# =============== live data (HACCP log only) ===============
class LiveData:
    """MQTT subscriber that keeps the rows and the engine's alerts for ``/haccp.csv``."""

    def __init__(self, prefix: str) -> None:
        from dashboard.mqtt_feed import MqttFeed
        env = broker_settings()
        self.buffer = state.Buffer()
        t = state.topics(prefix)
        self.feed = MqttFeed(env, [t["data"], t["sensors"], t["alerts"]], self._on, role="web")

    def _on(self, topic: str, data: bytes) -> None:
        self.buffer.add_message(state.kind_of(topic, self.feed.settings.prefix), data)

    def start(self) -> "LiveData":
        self.feed.start()
        return self

    def stop(self) -> None:
        self.feed.stop()

    def frame_and_alerts(self) -> tuple[pd.DataFrame, list]:
        snap = self.buffer.snapshot()
        return state.to_frame(snap.rows), sorted(snap.alerts, key=state.alert_seconds)


def haccp_csv(df: pd.DataFrame, alerts: list) -> str | None:
    """HACCP daily log as CSV text (alerts de-duplicated as the bot sends them); None without data."""
    if df.empty:
        return None
    sent = Deduplicator().filter(sorted(alerts, key=state.alert_seconds))
    return haccp.daily_log(df, sent).to_csv(index=False, lineterminator="\n")


# =============== HTTP ===============
class Handler(SimpleHTTPRequestHandler):
    """Static files of dashboard/web plus the dynamic routes."""

    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript",
                      ".css": "text/css", ".json": "application/json", ".woff2": "font/woff2",
                      ".html": "text/html", ".md": "text/plain", ".txt": "text/plain"}

    def __init__(self, *args, app: "App", **kwargs) -> None:
        self.app = app
        super().__init__(*args, directory=str(WEB), **kwargs)

    def log_message(self, fmt: str, *args) -> None:   # quiet: one line per request at debug level
        LOG.debug("%s %s", self.address_string(), fmt % args)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _send(self, code: int, body: str, ctype: str, extra: dict | None = None) -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        path = self.path.split("?", 1)[0]
        if path == "/config.json":
            return self._send(200, json.dumps(self.app.config()), "application/json")
        if path == "/haccp.csv":
            df, alerts = self.app.frame_and_alerts()
            text = haccp_csv(df, alerts)
            if text is None:
                return self._send(404, "No reading received yet: the HACCP log is empty.\n",
                                  "text/plain; charset=utf-8")
            return self._send(200, text, "text/csv; charset=utf-8",
                              {"Content-Disposition": 'attachment; filename="haccp_daily_log.csv"'})
        if path == "/replay/events":
            return self._sse()
        if path.endswith((".py", ".pyc")) or "__pycache__" in path:
            return self._send(404, "Not found\n", "text/plain")
        return super().do_GET()

    def _sse(self) -> None:
        replay = self.app.ensure_replay()
        if replay is None:
            return self._send(404, "Replay not available: no CSV file.\n", "text/plain")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = self.app.hub.join()
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while not self.app.closing.is_set():
                try:
                    event, data = q.get(timeout=SSE_KEEPALIVE_S)
                    chunk = f"event: {event}\ndata: {data}\n\n"
                except queue.Empty:
                    chunk = ": keepalive\n\n"
                self.wfile.write(chunk.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError) as exc:
            LOG.debug("replay stream to %s closed: %s", self.address_string(), type(exc).__name__)
            self.close_connection = True
        finally:
            self.app.hub.leave(q)

    def handle_one_request(self) -> None:
        """A page that disconnects mid-request is normal (reload, closed tab): debug log only."""
        try:
            super().handle_one_request()
        except (ConnectionError, TimeoutError) as exc:
            LOG.debug("client %s went away: %s", self.address_string(), type(exc).__name__)
            self.close_connection = True


class App:
    """Server state: config, the optional replay and the optional live subscriber."""

    def __init__(self, replay_path: Path | None = None, speed: float = 60.0, start_h: float | None = None,
                 pcm: float | None = None, maintenance: bool = False, live: bool = True,
                 replay_factory: Callable[..., Replay] = Replay) -> None:
        self.hub = Hub()
        self.closing = threading.Event()
        self.replay_path = Path(replay_path) if replay_path else None
        self._replay_args = dict(speed=speed, start_h=start_h, pcm=pcm, maintenance=maintenance)
        self._factory = replay_factory
        self._lock = threading.Lock()
        self.replay: Replay | None = None
        self.live = None
        if live and self.replay_path is None:
            self.live = LiveData(broker_settings().prefix).start()
        self.hub.on_join = self._on_join

    def config(self) -> dict:
        info = None
        if self.replay_path is not None:
            info = {"file": self.replay_path.name, "speed": self._replay_args["speed"]}
        return page_config(info, replay_available=DEFAULT_REPLAY.exists())

    def ensure_replay(self) -> Replay | None:
        """The replay (created and started on first use, default file when none was given)."""
        with self._lock:
            if self.replay is None:
                path = self.replay_path or (DEFAULT_REPLAY if DEFAULT_REPLAY.exists() else None)
                if path is None:
                    return None
                self.replay = self._factory(path, self.hub, **self._replay_args)
                self.replay.start()
            return self.replay

    def _on_join(self) -> None:
        if self.replay is not None:
            self.replay.engine.request_history()

    def frame_and_alerts(self) -> tuple[pd.DataFrame, list]:
        if self.replay is not None:
            return self.replay.frame_and_alerts()
        if self.live is not None:
            return self.live.frame_and_alerts()
        return pd.DataFrame(), []

    def close(self) -> None:
        self.closing.set()
        if self.replay is not None:
            self.replay.stop()
        if self.live is not None:
            self.live.stop()


class Server(ThreadingHTTPServer):
    """HTTP server where a page that goes away (reload, closed tab, SSE stream cut) is not an error."""

    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            LOG.debug("client %s went away: %s", client_address[0], type(exc).__name__)
            return
        super().handle_error(request, client_address)


def make_server(app: App, host: str = "127.0.0.1", port: int = PORT) -> ThreadingHTTPServer:
    """HTTP server for ``app`` (``port`` 0 picks a free port, for tests)."""
    srv = Server((host, port), partial(Handler, app=app))
    srv.daemon_threads = True
    return srv


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--host", default="127.0.0.1", help="interface to listen on (default: this computer only)")
    p.add_argument("--replay", type=Path, default=None, help="CSV file to replay instead of the live MQTT data")
    p.add_argument("--speed", type=float, default=60.0, help="replay speed (60 = one simulated minute per second)")
    p.add_argument("--start-h", type=float, default=None,
                   help="replay: hour of the file to start playing at (default: 30 min before the first cut)")
    p.add_argument("--pcm", type=float, default=None,
                   help="replay: kg of ice packs (default: from the file name, else 0)")
    p.add_argument("--maintenance", action="store_true", help="replay: also run the maintenance rules")
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args(argv)
    app = App(args.replay, args.speed, args.start_h, args.pcm, args.maintenance)
    srv = make_server(app, args.host, args.port)
    mode = f"replay of {args.replay} at x{args.speed:g}" if args.replay else f"live, prefix {broker_settings().prefix}"
    LOG.info("web view on http://localhost:%d (%s)", srv.server_address[1], mode)
    warning = default_prefix_warning(broker_settings().prefix)
    if warning and not args.replay:
        LOG.warning(warning)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        LOG.info("stopped by user")
    finally:
        app.close()
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
