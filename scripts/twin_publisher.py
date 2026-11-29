"""Publish the digital twin's sensor readings to MQTT (software-in-the-loop demo).

The twin (v2 by default, :func:`coldroom.twin_v2.simulate`; v1 with ``--twin v1``) is simulated
once, then its rows are paced with :func:`coldroom.twin.pace` (speed 60 = 1 simulated minute per
second) and published on ``{prefix}/twin/sensors`` (docs/interfaces.md 2.1, schema
docs/schemas/sensors.json). The ESP32 sketch in TWIN mode subscribes to that topic.

Broker host, port and topic prefix come from ``.env`` (``MQTT_HOST``, ``MQTT_PORT``,
``MQTT_PREFIX``; optional ``MQTT_USER``/``MQTT_PASSWORD``) and can be overridden on the command
line. Run from anywhere::

    python scripts/twin_publisher.py --scenario power_cut --pcm 3 --speed 60
    python scripts/twin_publisher.py --scenario door_open --onset-h 0.1 --dry-run --max-messages 20
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

import pandas as pd
import paho.mqtt.client as mqtt
from dotenv import load_dotenv

from coldroom import twin, twin_v2
from coldroom.config import ROOM, SCENARIOS

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("twin_publisher")

# Contract defaults (docs/interfaces.md 2): public demo broker and topic prefix; not secrets.
DEFAULT_HOST = "broker.hivemq.com"
DEFAULT_PORT = 1883
DEFAULT_PREFIX = "coldroom/7ara"
TOPIC_SUFFIX = "twin/sensors"
# Choice: reconnect backoff doubles from 1 s up to 30 s (paho's own default range is 1-120 s;
# 30 s keeps a demo from stalling for minutes after a short network drop).
BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 30.0
KEEPALIVE_S = 60          # choice: paho's default keepalive
CONNACK_TIMEOUT_S = 10.0  # choice: wait this long for the broker's CONNACK before retrying
DROP_LOG_S = 10.0         # choice: at most one "messages dropped" warning per 10 s


def to_message(row: Mapping) -> dict:
    """``twin/sensors`` payload of one twin row: the sensor fields only, plus ``T_out``.

    Temperatures keep 4 decimals (the v2 twin quantises to the DS18B20 0.0625 degC step);
    the current is clipped at 0 A (schema minimum).
    """
    return {
        "t": pd.Timestamp(row["timestamp"]).strftime("%Y-%m-%dT%H:%M:%S"),
        "T_room": round(float(row["T_room"]), 4),
        "T_evap": round(float(row["T_evap"]), 4),
        "T_cond": round(float(row["T_cond"]), 4),
        "door_open": int(row["door_open"]),
        "current_A": round(max(float(row["current_A"]), 0.0), 3),
        "mains_ok": int(row["mains_ok"]),
        "T_out": round(float(row["T_out"]), 2),
    }


def twin_rows(args: argparse.Namespace) -> Iterator[dict]:
    """Simulate the chosen twin once and yield its rows paced at ``args.speed``."""
    kwargs = {"pcm_kg": args.pcm, "hours": args.hours, "onset_h": args.onset_h,
              "cut_h": args.cut_h, "seed": args.seed}
    sim = twin_v2.simulate if args.twin == "v2" else twin.simulate
    df = sim(args.scenario, **kwargs)
    LOG.info("twin %s, scenario %s: %d rows of %.0f s", args.twin, args.scenario, len(df), ROOM.dt)
    return twin.pace(df.to_dict("records"), args.speed, ROOM.dt)


class DropLog:
    """Count messages dropped while disconnected; warn at most once per ``interval_s``."""

    def __init__(self, interval_s: float = DROP_LOG_S,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """``clock`` is injectable for tests."""
        self.interval_s, self.clock = interval_s, clock
        self.pending, self.last = 0, -float("inf")

    def note(self) -> None:
        """Record one dropped message; log the count if the interval has passed."""
        self.pending += 1
        now = self.clock()
        if now - self.last >= self.interval_s:
            LOG.warning("MQTT not connected: %d message(s) dropped (QoS 0)", self.pending)
            self.pending, self.last = 0, now


class Broker:
    """paho-mqtt client with a bounded connect-with-backoff and paho's automatic reconnect."""

    def __init__(self, host: str, port: int, user: str | None, password: str | None) -> None:
        """Create the client (random client id, so several publishers can run at once)."""
        self.host, self.port = host, port
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"crg-twin-{uuid.uuid4().hex[:8]}")
        if user:
            self.client.username_pw_set(user, password or None)
        self.client.reconnect_delay_set(min_delay=int(BACKOFF_MIN_S), max_delay=int(BACKOFF_MAX_S))
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self._connack = threading.Event()
        self._accepted = False

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        """Log the (re)connection and release :meth:`connect`."""
        self._accepted = not reason_code.is_failure
        self._connack.set()
        LOG.info("MQTT connect to %s:%d: %s", self.host, self.port, reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        """Log the loss; paho's network thread reconnects with backoff."""
        LOG.warning("MQTT disconnected (%s), reconnecting", reason_code)

    def connect(self, max_retries: int) -> bool:
        """Try to connect, doubling the wait between attempts; False after ``max_retries`` failures.

        ``max_retries`` = 0 keeps trying forever.
        """
        attempt, wait = 0, BACKOFF_MIN_S
        while True:
            attempt += 1
            try:
                self._connack.clear()
                self.client.connect(self.host, self.port, keepalive=KEEPALIVE_S)
                self.client.loop_start()
                # TCP is up; publish only once the broker has accepted the session (on_connect)
                if self._connack.wait(CONNACK_TIMEOUT_S) and self._accepted:
                    return True
                self.client.loop_stop()
                LOG.warning("MQTT broker %s:%d did not accept the connection within %g s, "
                            "attempt %d", self.host, self.port, CONNACK_TIMEOUT_S, attempt)
            except (OSError, ValueError) as exc:     # refused, timeout, DNS failure
                LOG.warning("cannot reach MQTT broker %s:%d (%s), attempt %d",
                            self.host, self.port, exc, attempt)
            if max_retries and attempt >= max_retries:
                return False
            time.sleep(wait)
            wait = min(2.0 * wait, BACKOFF_MAX_S)

    def publish(self, topic: str, payload: str) -> bool:
        """Publish at QoS 0 (contract); False if the client is not connected right now."""
        return self.client.publish(topic, payload, qos=0).rc == mqtt.MQTT_ERR_SUCCESS

    def close(self) -> None:
        """Disconnect, then stop the network thread."""
        self.client.disconnect()
        self.client.loop_stop()


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Command line; broker settings default to ``.env``, then to the contract defaults."""
    load_dotenv(ROOT / ".env")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--scenario", choices=SCENARIOS, default="power_cut")
    p.add_argument("--pcm", type=float, default=0.0, help="kg of PCM (ice) in the room")
    p.add_argument("--speed", type=float, default=60.0,
                   help="simulated seconds per real second (60 = 1 min/s; "
                        "0 = no pacing, --dry-run only)")
    p.add_argument("--twin", choices=("v2", "v1"), default="v2")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--hours", type=float, default=None, help="simulated duration (twin default)")
    p.add_argument("--onset-h", type=float, default=None,
                   help="fault / cut / door onset in simulated hours (twin default 12 h)")
    p.add_argument("--cut-h", type=float, default=None, help="power-cut length (twin default)")
    p.add_argument("--host", default=os.getenv("MQTT_HOST") or DEFAULT_HOST)
    p.add_argument("--port", type=int, default=int(os.getenv("MQTT_PORT") or DEFAULT_PORT))
    p.add_argument("--prefix", default=os.getenv("MQTT_PREFIX") or DEFAULT_PREFIX)
    p.add_argument("--max-retries", type=int, default=0,
                   help="give up after this many failed connection attempts (0 = keep trying)")
    p.add_argument("--max-messages", type=int, default=0, help="stop after N messages (0 = all)")
    p.add_argument("--dry-run", action="store_true", help="print JSON lines, no MQTT")
    args = p.parse_args(argv)
    if args.speed <= 0 and not args.dry_run:
        p.error("--speed must be > 0 when publishing (unpaced rows would flood the broker); "
                "--speed 0 is only allowed with --dry-run")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    """Run the publisher; returns the process exit code (0 also when the broker is unreachable)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args(argv)
    topic = f"{args.prefix}/{TOPIC_SUFFIX}"
    broker = None
    if not args.dry_run:
        broker = Broker(args.host, args.port, os.getenv("MQTT_USER"), os.getenv("MQTT_PASSWORD"))
        if not broker.connect(args.max_retries):
            LOG.warning("MQTT broker %s:%d unreachable after %d attempt(s); nothing published",
                        args.host, args.port, args.max_retries)
            return 0
        LOG.info("publishing on %s at speed %g", topic, args.speed)
    sent, drops = 0, DropLog()
    try:
        for row in twin_rows(args):
            payload = json.dumps(to_message(row))
            if broker is None:
                print(payload, flush=True)
            elif not broker.publish(topic, payload):
                drops.note()
            sent += 1
            if args.max_messages and sent >= args.max_messages:
                break
    except KeyboardInterrupt:
        LOG.info("stopped by user")
    finally:
        if broker is not None:
            broker.close()
    LOG.info("%d message(s) %s", sent, "printed" if broker is None else "sent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
