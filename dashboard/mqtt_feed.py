"""Background MQTT subscriber shared by the dashboard, the alert engine and the Telegram bot.

paho-mqtt runs its network loop in its own thread (``loop_start``); the connection is opened
with ``connect_async``, so nothing blocks the caller, an unreachable broker is retried with
backoff by paho, and the subscriptions are renewed on every (re)connection. Broker settings come
from ``.env`` (``MQTT_HOST``, ``MQTT_PORT``, ``MQTT_PREFIX``, optional ``MQTT_USER`` /
``MQTT_PASSWORD``), with the contract defaults of docs/interfaces.md 2.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]

# Contract defaults (docs/interfaces.md 2): public demo broker and topic prefix; not secrets.
DEFAULT_HOST = "broker.hivemq.com"
DEFAULT_PORT = 1883
DEFAULT_PREFIX = "coldroom/7ara"
# Choice: reconnect backoff 1 s doubling to 30 s, keepalive 60 s (same as scripts/twin_publisher.py).
BACKOFF_MIN_S = 1
BACKOFF_MAX_S = 30
KEEPALIVE_S = 60
# Choice: the broker counts as unreachable after 10 s without a connection (the screen then
# suggests switching to Replay).
UNREACHABLE_S = 10.0


@dataclass(frozen=True)
class BrokerSettings:
    """Where to connect (password never printed: see :meth:`__repr__`)."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    prefix: str = DEFAULT_PREFIX
    user: str | None = None
    password: str | None = None

    def __repr__(self) -> str:
        return f"BrokerSettings(host={self.host!r}, port={self.port}, prefix={self.prefix!r})"


def broker_settings(env_path: Path | None = ROOT / ".env") -> BrokerSettings:
    """Settings from ``.env`` (loaded into the environment), then the contract defaults."""
    if env_path is not None:
        load_dotenv(env_path)
    return BrokerSettings(host=os.getenv("MQTT_HOST") or DEFAULT_HOST,
                          port=int(os.getenv("MQTT_PORT") or DEFAULT_PORT),
                          prefix=os.getenv("MQTT_PREFIX") or DEFAULT_PREFIX,
                          user=os.getenv("MQTT_USER") or None,
                          password=os.getenv("MQTT_PASSWORD") or None)


class MqttFeed:
    """Subscribe to ``topics`` in a background thread and hand every message to ``on_message``.

    ``on_message(topic, payload_bytes)`` runs on paho's thread: it must be quick and thread-safe
    (e.g. :meth:`dashboard.state.Buffer.add_message`). Exceptions inside it are logged and never
    stop the network loop.
    """

    def __init__(self, settings: BrokerSettings, topics: Sequence[str],
                 on_message: Callable[[str, bytes], object], role: str = "dash",
                 client=None, clock: Callable[[], float] = time.monotonic) -> None:
        """``role`` only tags the random client id (several clients can run at once);
        ``client`` (a paho client) and ``clock`` are injectable for tests."""
        self.settings, self.topics, self._handler = settings, list(topics), on_message
        self._clock = clock
        self.client = client if client is not None else mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=f"crg-{role}-{uuid.uuid4().hex[:8]}")
        if settings.user:
            self.client.username_pw_set(settings.user, settings.password or None)
        self.client.reconnect_delay_set(min_delay=BACKOFF_MIN_S, max_delay=BACKOFF_MAX_S)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.on_connect_fail = self._on_connect_fail
        self._connected = threading.Event()
        self.started_at: float | None = None
        self.last_error: str | None = None
        self._down_since: float | None = None     # no connection since this instant

    # ---------- paho callbacks (network thread) ----------
    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            self.last_error = str(reason_code)
            LOG.warning("MQTT broker refused the connection: %s", reason_code)
            return
        self._connected.set()
        self.last_error, self._down_since = None, None
        client.subscribe([(t, 0) for t in self.topics])
        LOG.info("MQTT connected to %s:%d, subscribed to %s", self.settings.host,
                 self.settings.port, ", ".join(self.topics))

    def _on_connect_fail(self, client, userdata) -> None:
        self.last_error = "connection failed"
        LOG.warning("MQTT connection to %s:%d failed; retrying", self.settings.host, self.settings.port)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        if self._connected.is_set():
            self._down_since = self._clock()
        self._connected.clear()
        LOG.warning("MQTT disconnected (%s); reconnecting", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        try:
            self._handler(msg.topic, msg.payload)
        except Exception:     # noqa: BLE001 - never kill the network thread
            LOG.exception("error while handling a message on %s", msg.topic)

    # ---------- caller side ----------
    def start(self) -> "MqttFeed":
        """Open the connection in the background (returns at once)."""
        self.started_at = self._down_since = self._clock()
        try:
            self.client.connect_async(self.settings.host, self.settings.port, keepalive=KEEPALIVE_S)
        except (OSError, ValueError) as exc:
            self.last_error = str(exc)
            LOG.warning("MQTT connect to %s:%d failed: %s", self.settings.host, self.settings.port, exc)
        self.client.loop_start()
        return self

    @property
    def connected(self) -> bool:
        """True while the broker session is up."""
        return self._connected.is_set()

    def unreachable(self, after_s: float = UNREACHABLE_S) -> bool:
        """True when there has been no connection for ``after_s`` seconds (since start or the last drop)."""
        if self.connected or self._down_since is None:
            return False
        return self._clock() - self._down_since >= after_s

    def wait_connected(self, timeout_s: float) -> bool:
        """Wait up to ``timeout_s`` for the connection."""
        return self._connected.wait(timeout_s)

    def publish(self, topic: str, payload: str) -> bool:
        """Publish at QoS 0 (contract); False if not connected right now."""
        if not self.connected:
            return False
        return self.client.publish(topic, payload, qos=0).rc == mqtt.MQTT_ERR_SUCCESS

    def stop(self) -> None:
        """Disconnect and stop the network thread."""
        try:
            self.client.disconnect()
        finally:
            self.client.loop_stop()
