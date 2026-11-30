"""Alert engine: compute the contract alerts from live data and publish them on ``guardian/alerts``.

docs/interfaces.md 2: ``{prefix}/guardian/alerts`` is published by the analytics (Python) and read
by the dashboard and the bot, so both show the same records. This process subscribes to
``{prefix}/guardian/data`` (ESP32) and, as a fallback when no ESP32 runs, ``{prefix}/twin/sensors``;
every ``--interval`` seconds it runs :class:`dashboard.analysis.Analyzer` (``alerts_for`` with the
food safe time) on everything received and publishes each alert it has not published yet
(QoS 0, one JSON record per message, docs/schemas/alert.json). The de-duplication rule of the
contract is applied by the consumers (dashboard, bot).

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

from dashboard import state  # noqa: E402
from dashboard.analysis import Analyzer  # noqa: E402
from dashboard.mqtt_feed import MqttFeed, broker_settings  # noqa: E402

LOG = logging.getLogger("alert_engine")
INTERVAL_S = 1.0   # choice: one analysis per second of real time


class AlertEngine:
    """Buffer of live rows plus the publication of new alerts (testable without a broker)."""

    def __init__(self, publish: Callable[[str, str], object], prefix: str, analyzer: Analyzer) -> None:
        """``publish(topic, payload)`` sends one message (paho client, or a fake in tests); a
        return value of False means "not sent" and the alert is tried again on the next step."""
        self.publish, self.prefix, self.analyzer = publish, prefix, analyzer
        self.topics = state.topics(prefix)
        self.buffer = state.Buffer()
        self._published: set[str] = set()
        self._generation = 0

    def on_message(self, topic: str, payload: bytes | str | dict) -> bool:
        """Store a ``guardian/data`` or ``twin/sensors`` message; other topics are ignored."""
        kind = state.kind_of(topic, self.prefix)
        if kind not in ("data", "sensors"):
            return False
        return self.buffer.add_message(kind, payload)

    def step(self) -> list[dict]:
        """Analyse the buffer and publish the alerts not published yet; returns them."""
        snap = self.buffer.snapshot()
        if snap.generation != self._generation:        # new recording: ids may repeat
            self._generation, self._published = snap.generation, set()
        new = [a for a in self.analyzer.alerts(state.to_frame(snap.rows)) if a.id not in self._published]
        out = []
        for a in new:
            rec = a.to_dict()
            rec["pcm_kg"] = self.analyzer.m_ice    # extra field (schema allows it): ice load used
            if self.publish(self.topics["alerts"], json.dumps(rec, ensure_ascii=False)) is False:
                continue                                 # not connected: retried on the next step
            self._published.add(a.id)
            LOG.info("alert %s (%s): %s", a.type, a.severity, a.message)
            out.append(rec)
        return out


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
        LOG.warning("not connected: alert kept for the next attempt")
        return False

    analyzer = Analyzer(args.pcm, args.room, maintenance=not args.no_maintenance)
    LOG.info("food safe-time range for %g kg: %s; tau: %s", args.pcm, analyzer.band.label(),
             "learned before each cut" if analyzer.tau_info is None else "commissioning (no-PCM history)")
    engine = AlertEngine(publish, args.prefix, analyzer)
    feed = MqttFeed(settings, [topics["data"], topics["sensors"]], engine.on_message, role="engine")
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
