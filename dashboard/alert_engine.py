"""Alert engine: compute the contract alerts from live data and publish them on ``guardian/alerts``.

docs/interfaces.md 2: ``{prefix}/guardian/alerts`` is published by the analytics (Python) and read
by the dashboard and the bot, so both show the same records. This process subscribes to
``{prefix}/guardian/data`` (ESP32) and, as a fallback when no ESP32 runs, ``{prefix}/twin/sensors``;
every ``--interval`` seconds it runs :class:`dashboard.analysis.Analyzer` (``alerts_for`` with the
food safe time) on everything received and publishes each alert it has not published yet
(QoS 0, one JSON record per message, docs/schemas/alert.json). The de-duplication rule of the
contract is applied by the consumers (dashboard, bot).

Since contract v1.4 it also publishes the derived state of the room for the web live view on
``{prefix}/guardian/state`` (:mod:`dashboard.web_state`, docs/schemas/state.json): after a step
that received a new frame, at most once per second, and every 5 s while nothing arrives (so the
page sees the stale status). The 6 h trace is added every 30 s, and to the next state after any
message on ``{prefix}/guardian/state/request``.

Run from the project root::

    python dashboard/alert_engine.py --pcm 0
    python dashboard/alert_engine.py --dry-run        # print the alerts instead of publishing
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from dashboard import state, web_state  # noqa: E402
from dashboard.analysis import Analyzer  # noqa: E402
from dashboard.mqtt_feed import MqttFeed, broker_settings  # noqa: E402

LOG = logging.getLogger("alert_engine")
INTERVAL_S = 1.0   # choice: one analysis per second of real time
STATE_MIN_S = 1.0  # contract v1.4: guardian/state at most once per second
STATE_IDLE_S = 5.0  # choice: state re-sent every 5 s without new frames (the page sees "stale")


class AlertEngine:
    """Buffer of live rows plus the publication of new alerts (testable without a broker)."""

    def __init__(self, publish: Callable[[str, str], object], prefix: str, analyzer: Analyzer,
                 clock: Callable[[], float] = time.monotonic, buffer: state.Buffer | None = None,
                 publish_state: bool = True) -> None:
        """``publish(topic, payload)`` sends one message (paho client, or a fake in tests); a
        return value of False means "not sent" and the alert is tried again on the next step.
        ``clock`` (real seconds) paces the state messages; ``buffer`` (e.g. one sharing a fake
        clock) replaces the default buffer in tests."""
        self.publish, self.prefix, self.analyzer = publish, prefix, analyzer
        self.topics = state.topics(prefix)
        self.state_topic = web_state.state_topic(prefix)
        self.request_topic = web_state.request_topic(prefix)
        self.buffer = buffer if buffer is not None else state.Buffer()
        self.clock, self.publish_state = clock, publish_state
        self.source: str | None = None      # overrides the snapshot source (serve.py replay)
        self.last_state: dict | None = None
        self._published: set[str] = set()
        self._generation = 0
        self._state_at = -float("inf")
        self._history_at = -float("inf")
        self._state_n = -1
        self._want_history = True

    def on_message(self, topic: str, payload: bytes | str | dict) -> bool:
        """Store a ``guardian/data`` or ``twin/sensors`` message; any message on
        ``guardian/state/request`` asks for the history; other topics are ignored."""
        if topic == self.request_topic:
            self.request_history()
            return True
        kind = state.kind_of(topic, self.prefix)
        if kind not in ("data", "sensors"):
            return False
        return self.buffer.add_message(kind, payload)

    def request_history(self) -> None:
        """Add the 6 h trace to the next state message."""
        self._want_history = True

    def step(self) -> list[dict]:
        """Analyse the buffer, publish the alerts not published yet (returned) and the state."""
        snap = self.buffer.snapshot()
        if snap.generation != self._generation:        # new recording: ids may repeat
            self._generation, self._published = snap.generation, set()
            self._want_history = True
        df = state.to_frame(snap.rows)
        records = self.analyzer.alerts(df)
        new = [a for a in records if a.id not in self._published]
        out = []
        for a in new:
            rec = a.to_dict()
            rec["pcm_kg"] = self.analyzer.m_ice    # extra field (schema allows it): ice load used
            if self.publish(self.topics["alerts"], json.dumps(rec, ensure_ascii=False)) is False:
                continue                                 # not connected: retried on the next step
            self._published.add(a.id)
            LOG.info("alert %s (%s): %s", a.type, a.severity, a.message)
            out.append(rec)
        if self.publish_state:
            self._publish_state(snap, df, records)
        return out

    def _publish_state(self, snap: state.Snapshot, df, records) -> None:
        """``guardian/state`` when a new frame arrived (at most 1/s), else every 5 s."""
        now = self.clock()
        fresh = snap.n_messages != self._state_n
        if now - self._state_at < (STATE_MIN_S if fresh else STATE_IDLE_S):
            return
        hist = self._want_history or now - self._history_at >= web_state.HISTORY_EVERY_S
        source = self.source or snap.source
        if df.empty:
            msg = web_state.waiting_state(self.analyzer.room, source)
        else:
            msg = web_state.build_state(df, records, band=self.analyzer.band, pcm_kg=self.analyzer.m_ice,
                                        age_s=snap.last_message_age_s, source=source, with_history=hist)
        if self.publish(self.state_topic, json.dumps(msg, ensure_ascii=False, allow_nan=False)) is False:
            return
        self._state_at, self._state_n, self.last_state = now, snap.n_messages, msg
        if hist and msg.get("history") is not None:
            self._history_at, self._want_history = now, False


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Command line; broker settings default to ``.env``, then to the contract defaults."""
    env = broker_settings()
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pcm", type=float, default=0.0, help="kg of ice / PCM in the room (safe-time forecast)")
    p.add_argument("--room", default=state.ROOM_DEFAULT, help="room id when the data has none")
    p.add_argument("--no-maintenance", action="store_true", help="skip the maintenance detection rules")
    p.add_argument("--interval", type=float, default=INTERVAL_S, help="seconds between two analyses")
    p.add_argument("--host", default=env.host)
    p.add_argument("--port", type=int, default=env.port)
    p.add_argument("--prefix", default=env.prefix)
    p.add_argument("--dry-run", action="store_true", help="print the alerts, do not publish them")
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run until Ctrl+C."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args(argv)
    env = broker_settings(None)
    settings = type(env)(args.host, args.port, args.prefix, env.user, env.password)
    topics = state.topics(args.prefix)
    holder: dict[str, MqttFeed] = {}

    def publish(topic: str, payload: str) -> bool:
        if args.dry_run:
            print(payload, flush=True)
            return True
        if holder["feed"].publish(topic, payload):
            return True
        if topic.endswith("/guardian/alerts"):
            LOG.warning("not connected: alert kept for the next attempt")
        return False

    analyzer = Analyzer(args.pcm, args.room, maintenance=not args.no_maintenance)
    LOG.info("food safe-time range for %g kg: %s; tau: %s", args.pcm, analyzer.band.label(),
             "learned before each cut" if analyzer.tau_info is None else "commissioning (no-PCM history)")
    engine = AlertEngine(publish, args.prefix, analyzer, publish_state=not args.dry_run)
    feed = MqttFeed(settings, [topics["data"], topics["sensors"], engine.request_topic],
                    engine.on_message, role="engine")
    holder["feed"] = feed
    feed.start()
    LOG.info("alert engine on %s:%d, prefix %s, PCM %g kg%s", args.host, args.port, args.prefix,
             args.pcm, " (dry run)" if args.dry_run else "")
    try:
        while True:
            try:
                engine.step()
            except Exception:     # noqa: BLE001 - keep publishing on stage whatever happens
                LOG.exception("error in the alert engine step")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        LOG.info("stopped by user")
    finally:
        feed.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
