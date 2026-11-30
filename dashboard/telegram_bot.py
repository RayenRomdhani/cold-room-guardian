"""Telegram bot: send each Cold-Room Guardian alert to the owner's phone, answer ``/status``.

Alerts come from ``{prefix}/guardian/alerts`` (published by ``dashboard/alert_engine.py``, the
default, ``--source alerts``) or are computed here from ``{prefix}/guardian/data`` (and the
``twin/sensors`` fallback) with the same ``alerts_for`` + food forecaster (``--source data``).
The de-duplication rule of docs/interfaces.md 2.4 (:class:`coldroom.alerts.Deduplicator`) decides
what is sent. Each alert's message and action go to ``TELEGRAM_CHAT_ID`` through the Bot API
``sendMessage``; ``/status`` (long polling with ``getUpdates``) answers with the latest
temperatures and, during a power cut, the safe time.

``TELEGRAM_TOKEN`` and ``TELEGRAM_CHAT_ID`` are read from ``.env`` only, never printed or logged.
Without them the bot runs as a dry run and prints the messages it would send. HTTP errors and
network loss never stop it: unsent messages are kept and retried with a doubling delay.

Run from the project root::

    python dashboard/telegram_bot.py                  # alerts from guardian/alerts
    python dashboard/telegram_bot.py --source data    # compute the alerts here
    python dashboard/telegram_bot.py --dry-run        # print, never send

Setup helpers (adapted from the Group 4 prototype), token read from ``.env``::

    python dashboard/telegram_bot.py --chat-id        # print the chat id(s) that messaged the bot
    python dashboard/telegram_bot.py --test           # send a test message to TELEGRAM_CHAT_ID
"""
from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from coldroom.alerts import Alert, Deduplicator  # noqa: E402
from dashboard import state  # noqa: E402
from dashboard.analysis import Analyzer, Band, load_margins, no_ambient_warning  # noqa: E402
from dashboard.mqtt_feed import MqttFeed, broker_settings  # noqa: E402

LOG = logging.getLogger("telegram_bot")
API = "https://api.telegram.org"
HTTP_TIMEOUT_S = 10.0        # same as the Group 4 brief's send_alert example
POLL_TIMEOUT_S = 25          # choice: long-polling wait of getUpdates (Telegram allows up to 50 s)
# Choice: retry delay doubles from 1 s up to 60 s after an HTTP or network error.
BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 60.0
STEP_S = 1.0                 # choice: alerts checked once per second
#: Test message of the Group 4 brief (Step 1.4).
TEST_MESSAGE = "Cold-Room Guardian: test message, the bot is working."
HELP = ("Cold-Room Guardian bot. I send an alert when something goes wrong in the cold room.\n"
        "Send /status to get the latest temperatures and, during a power cut, the safe time.")


# =============== settings and formatting ===============
def load_telegram_config(env_path: Path = ROOT / ".env") -> tuple[str | None, str | None]:
    """``(TELEGRAM_TOKEN, TELEGRAM_CHAT_ID)`` from the ``.env`` file only (None when empty or missing)."""
    if not Path(env_path).exists():
        return None, None
    values = dotenv_values(env_path)
    token = (values.get("TELEGRAM_TOKEN") or "").strip() or None
    chat = (values.get("TELEGRAM_CHAT_ID") or "").strip() or None
    return token, chat


def format_alert(a: Alert, band: Band | None = None) -> str:
    """Text sent for one alert: header, the plain-language message, the action (once).

    For a power cut whose record has a validated range, the lower end of that range (the time
    to plan with) is added, with ``band``'s label (e.g. "covered 15/16 test cuts"). The message
    itself quotes the point forecast (wording of coldroom.alerts).
    """
    lines = [f"Cold-Room Guardian - {a.room}", a.message]
    if a.type == "power_cut" and a.cut_start and a.safe_time_lo_min is not None \
            and a.safe_time_hi_min is not None and a.safe_time_lo_min != a.air_safe_time_min:
        try:
            start = pd.Timestamp(a.cut_start)
            lo = state.fmt_clock(start + pd.Timedelta(minutes=a.safe_time_lo_min))
            label = f"; {band.label()}" if band is not None and band.validated else ""
            lines.append(f"To be safe, plan for {lo} (lower end of the tested range{label}).")
        except (ValueError, TypeError):
            pass
    if a.action and a.action not in a.message:
        lines.append(f"What to do: {a.action}")
    return "\n".join(lines)


def format_status(snap: state.Snapshot, alerts: Sequence[Alert], band: Band | None = None) -> str:
    """Answer to ``/status``: latest readings and the power-cut countdown, if any."""
    df = state.to_frame(snap.rows)
    k = state.kpis(df)
    if k is None:
        return "Cold-Room Guardian: no reading received yet."
    lines = [f"Cold-Room Guardian - status at {state.fmt_clock(k.time)}",
             f"Room air: {k.T_room:.1f} °C",
             f"Food (estimated): {k.T_food:.1f} °C"]
    if k.T_out is not None:
        lines.append(f"Outside the room: {k.T_out:.1f} °C")
    lines.append(f"Compressor: {'ON' if k.compressor_on else 'OFF'} ({k.current_A:.1f} A)")
    lines.append(f"Door: {'OPEN for %.0f min' % k.door_open_min if k.door_open else 'closed'}")
    lines.append(f"Mains power: {'OK' if k.mains_ok else 'POWER CUT'}")
    cd = state.countdown(df, alerts)
    if cd is None:
        lines.append("No power cut.")
    else:
        label, warning = band.range_texts(cd.history_h) if band else (None, None)
        lines.append(state.describe_countdown(cd, label, warning))
    if cd is not None and not cd.ambient_probe:
        lines.append(no_ambient_warning())
    return "\n".join(lines)


# =============== Telegram API with backoff ===============
@dataclass
class Backoff:
    """Doubling retry delay: ``fail`` lengthens it, ``ok`` resets it."""

    min_s: float = BACKOFF_MIN_S
    max_s: float = BACKOFF_MAX_S
    delay: float = 0.0
    next_at: float = 0.0

    def fail(self, now: float, at_least: float = 0.0) -> None:
        """One more failure at ``now``; wait at least ``at_least`` (Telegram's retry_after)."""
        self.delay = self.min_s if self.delay == 0 else min(2 * self.delay, self.max_s)
        self.delay = max(self.delay, at_least)
        self.next_at = now + self.delay

    def ok(self) -> None:
        """Success: no wait."""
        self.delay, self.next_at = 0.0, 0.0


class Telegram:
    """``sendMessage`` / ``getUpdates`` with an outbox; a dry run (no token) only prints.

    The token is part of the request URL only; every log line goes through :meth:`_redact`.
    """

    def __init__(self, token: str | None, chat_id: str | None, session=None,
                 clock: Callable[[], float] = time.monotonic, api: str = API) -> None:
        """``session``: object with ``post`` / ``get`` like :mod:`requests` (fake in tests)."""
        self._token, self.chat_id = token, chat_id
        self.dry_run = not (token and chat_id)
        self._session = session if session is not None else requests.Session()
        self._clock, self._api = clock, api
        self._outbox: deque[tuple[int, str]] = deque()
        self._seq = 0
        self._retry_after = 0.0
        self._lock = threading.Lock()
        self.backoff = Backoff()

    @property
    def pending(self) -> int:
        """Messages waiting to be sent."""
        return len(self._outbox)

    def _redact(self, text: str) -> str:
        return text.replace(self._token, "<TOKEN>") if self._token else text

    def _call(self, method: str, http: str, payload: dict, timeout: float) -> dict | None:
        """One Bot API call; None on any error (logged without the token)."""
        url = f"{self._api}/bot{self._token}/{method}"
        try:
            if http == "post":
                resp = self._session.post(url, data=payload, timeout=timeout)
            else:
                resp = self._session.get(url, params=payload, timeout=timeout)
        except Exception as exc:     # noqa: BLE001 - network or library error: never crash the bot
            LOG.warning("Telegram %s failed: %s", method, self._redact(f"{type(exc).__name__}: {exc}"))
            return None
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if not getattr(resp, "ok", False) or not body.get("ok"):
            self._retry_after = float((body.get("parameters") or {}).get("retry_after", 0) or 0)
            LOG.warning("Telegram %s: HTTP %s %s", method, getattr(resp, "status_code", "?"),
                        self._redact(str(body.get("description", ""))))
            return None
        return body

    def send(self, text: str) -> bool:
        """Queue ``text`` for the owner's chat and try to send it now; True if it went out."""
        if self.dry_run:
            print(f"[DRY RUN] would send to Telegram:\n{text}\n", flush=True)
            return True
        with self._lock:
            self._seq += 1
            item = (self._seq, text)
            self._outbox.append(item)
        self.flush()
        return item not in self._outbox

    def flush(self) -> int:
        """Send queued messages in order unless still backing off; returns how many went out."""
        if self.dry_run:
            return 0
        sent = 0
        with self._lock:
            while self._outbox:
                now = self._clock()
                if now < self.backoff.next_at:
                    break
                self._retry_after = 0.0
                body = self._call("sendMessage", "post",
                                  {"chat_id": self.chat_id, "text": self._outbox[0][1]}, HTTP_TIMEOUT_S)
                if body is None:
                    self.backoff.fail(now, self._retry_after)
                    LOG.info("%d message(s) waiting; next try in %.0f s", len(self._outbox), self.backoff.delay)
                    break
                self._outbox.popleft()
                self.backoff.ok()
                sent += 1
        return sent

    def chats(self) -> list[dict] | None:
        """Chats that sent the bot a message (``getUpdates``, no offset: nothing is consumed).

        ``[{"id", "type", "name"}]`` without duplicates, None on error or without a token.
        """
        if not self._token:
            return None
        body = self._call("getUpdates", "get", {"timeout": 0}, HTTP_TIMEOUT_S)
        if body is None:
            return None
        out: dict[str, dict] = {}
        for u in body.get("result") or []:
            msg = u.get("message") or u.get("edited_message") or u.get("my_chat_member") or {}
            chat = msg.get("chat") or {}
            if "id" in chat:
                name = chat.get("title") or chat.get("first_name") or chat.get("username") or ""
                out.setdefault(str(chat["id"]), {"id": str(chat["id"]), "type": chat.get("type", "?"),
                                                 "name": name})
        return list(out.values())

    def get_updates(self, offset: int | None) -> list[dict] | None:
        """Long-poll ``getUpdates``; None on error (the caller backs off)."""
        if self.dry_run:
            return []
        params = {"timeout": POLL_TIMEOUT_S, "allowed_updates": '["message"]'}
        if offset is not None:
            params["offset"] = offset
        body = self._call("getUpdates", "get", params, POLL_TIMEOUT_S + HTTP_TIMEOUT_S)
        return None if body is None else list(body.get("result") or [])


# =============== bot ===============
class Bot:
    """Alerts in, Telegram messages out; ``/status`` from the owner's chat."""

    def __init__(self, tg: Telegram, analyzer: Analyzer | None = None, prefix: str | None = None,
                 band: Band | None = None) -> None:
        """With ``analyzer`` the alerts are computed from the data; else read from guardian/alerts.

        ``band``: validated range for the room's ice load (label in the messages); default the
        analyzer's band.
        """
        self.tg, self.analyzer, self.prefix = tg, analyzer, prefix
        self.band = band if band is not None else (analyzer.band if analyzer is not None else None)
        self._bands: dict[float, Band] = {}
        self.buffer = state.Buffer()
        self.dedup = Deduplicator()
        self.alerts: list[Alert] = []
        self.offset: int | None = None
        self._generation = 0

    def on_message(self, topic: str, payload: bytes | str | dict, prefix: str | None = None) -> bool:
        """Store one MQTT message (data, sensors, alerts) in the buffer."""
        kind = state.kind_of(topic, prefix or self.prefix or "")
        if kind == "alerts" and self.analyzer is not None:
            return False                       # computing here: ignore published alerts
        return self.buffer.add_message(kind, payload)

    def current_band(self) -> Band | None:
        """Band of the ice load the alert engine announces (``pcm_kg`` in its records), else ours."""
        kg = self.buffer.snapshot().pcm_kg if self.analyzer is None else None
        if kg is None:
            return self.band
        if kg not in self._bands:
            self._bands[kg] = load_margins(kg)
        return self._bands[kg]

    def step(self) -> int:
        """Send the alerts that pass the de-duplication rule; returns how many."""
        snap = self.buffer.snapshot()
        if snap.generation != self._generation:
            self._generation, self.dedup = snap.generation, Deduplicator()
        if self.analyzer is not None:
            current = self.analyzer.alerts(state.to_frame(snap.rows))
        else:
            current = sorted(snap.alerts, key=state.alert_seconds)
        self.alerts = list(current)
        new = self.dedup.filter(current)
        for a in new:
            LOG.info("sending alert %s (%s)", a.type, a.severity)
            self.tg.send(format_alert(a, self.current_band()))
        self.tg.flush()
        return len(new)

    def handle_update(self, update: dict) -> None:
        """Answer ``/status``, ``/start`` and ``/help`` from the owner's chat; ignore other chats."""
        uid = update.get("update_id")
        if isinstance(uid, int):
            self.offset = max(self.offset or 0, uid + 1)
        msg = update.get("message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        text = (msg.get("text") or "").strip().lower()
        if not text.startswith("/"):
            return
        if chat != str(self.tg.chat_id):
            LOG.info("command from another chat ignored")
            return
        command = text.split()[0].split("@")[0]
        if command == "/status":
            self.tg.send(format_status(self.buffer.snapshot(), self.alerts, self.current_band()))
        elif command in ("/start", "/help"):
            self.tg.send(HELP)

    def poll_forever(self, stop: threading.Event) -> None:
        """Long-polling loop for commands (own thread); backs off on errors, never raises."""
        backoff = Backoff()
        while not stop.is_set():
            try:
                updates = self.tg.get_updates(self.offset)
            except Exception:     # noqa: BLE001 - the poll thread must never die
                LOG.exception("getUpdates failed")
                updates = None
            if updates is None:
                backoff.fail(time.monotonic())
                stop.wait(backoff.delay)
                continue
            backoff.ok()
            for u in updates:
                try:
                    self.handle_update(u)
                except Exception:     # noqa: BLE001 - one bad update must not stop the bot
                    LOG.exception("error while handling an update")


class RedactFilter(logging.Filter):
    """Removes the token from every log record, tracebacks included.

    The traceback (``exc_info`` / ``exc_text``) and ``stack_info`` are formatted here, redacted
    and appended to the message; ``exc_info`` is then cleared so no handler formats the raw
    traceback again.
    """

    def __init__(self, secret: str | None) -> None:
        super().__init__()
        self.secret = secret

    def redact(self, text: str) -> str:
        """``text`` without the secret."""
        return text.replace(self.secret, "<TOKEN>") if self.secret else text

    def filter(self, record: logging.LogRecord) -> bool:
        if not self.secret:
            return True
        msg = record.getMessage()
        extra = []
        if record.exc_info:
            extra.append(logging.Formatter().formatException(record.exc_info))
        elif record.exc_text:
            extra.append(record.exc_text)
        if record.stack_info:
            extra.append(record.stack_info)
        if extra or self.secret in msg:
            record.msg = self.redact("\n".join([msg, *extra]))
            record.args = ()
            record.exc_info, record.exc_text, record.stack_info = None, None, None
        return True


def install_excepthooks(secret: str | None) -> None:
    """``sys.excepthook`` and ``threading.excepthook`` that print redacted tracebacks."""
    red = RedactFilter(secret)

    def main_hook(exc_type, exc, tb) -> None:
        sys.stderr.write(red.redact("".join(traceback.format_exception(exc_type, exc, tb))))

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        name = args.thread.name if args.thread else "?"
        text = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
        sys.stderr.write(red.redact(f"Exception in thread {name}:\n{text}"))

    sys.excepthook, threading.excepthook = main_hook, thread_hook


# =============== setup helpers (adapted from the Group 4 prototype) ===============
def cmd_chat_id(tg: Telegram) -> int:
    """Print the chat id(s) that messaged the bot; exit code 0 when at least one was found."""
    if not tg._token:
        print("TELEGRAM_TOKEN is missing in .env: paste the token from @BotFather first.")
        return 1
    chats = tg.chats()
    if chats is None:
        print("Could not reach Telegram (see the log line above); check the token and the network.")
        return 1
    if not chats:
        print("No chat yet: open your bot in Telegram, press Start (or send any message), then run again.")
        return 1
    for c in chats:
        print(f"Chat id: {c['id']}  ({c['type']}{', ' + c['name'] if c['name'] else ''})")
    print("Put the id after TELEGRAM_CHAT_ID= in .env.")
    return 0


def cmd_test(tg: Telegram) -> int:
    """Send the brief's test message to TELEGRAM_CHAT_ID; exit code 0 when it went out."""
    if tg.dry_run:
        tg.send(TEST_MESSAGE)
        print("Not sent: TELEGRAM_TOKEN and TELEGRAM_CHAT_ID are both needed in .env (or --dry-run was given).")
        return 1
    ok = tg.send(TEST_MESSAGE)
    print("Test message sent: check your phone." if ok else "Test message NOT sent (see the log line above).")
    return 0 if ok else 1


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Command line; broker settings default to ``.env``, then to the contract defaults."""
    env = broker_settings()
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--source", choices=("alerts", "data"), default="alerts",
                   help="alerts: read guardian/alerts (alert engine running); data: compute them here")
    p.add_argument("--pcm", type=float, default=0.0,
                   help="kg of ice / PCM in the room (forecast with --source data; range label always)")
    p.add_argument("--room", default=state.ROOM_DEFAULT)
    p.add_argument("--dry-run", action="store_true", help="print the messages, never send")
    helper = p.add_mutually_exclusive_group()
    helper.add_argument("--chat-id", action="store_true",
                        help="setup: print the chat id(s) that messaged the bot, then exit")
    helper.add_argument("--test", action="store_true", help="setup: send a test message, then exit")
    p.add_argument("--env", type=Path, default=ROOT / ".env", help="file holding TELEGRAM_TOKEN / _CHAT_ID")
    p.add_argument("--host", default=env.host)
    p.add_argument("--port", type=int, default=env.port)
    p.add_argument("--prefix", default=env.prefix)
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run until Ctrl+C."""
    args = parse_args(argv)
    token, chat = (None, None) if args.dry_run else load_telegram_config(args.env)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for h in logging.getLogger().handlers:
        h.addFilter(RedactFilter(token))
    install_excepthooks(token)
    for noisy in ("urllib3", "requests"):          # their DEBUG lines contain the request URL
        logging.getLogger(noisy).setLevel(logging.WARNING)
    tg = Telegram(token, chat)
    if args.chat_id:
        return cmd_chat_id(Telegram(*load_telegram_config(args.env)))
    if args.test:
        return cmd_test(tg)
    if tg.dry_run:
        LOG.info("dry run: %s; messages are printed, nothing is sent",
                 "--dry-run given" if args.dry_run else "no TELEGRAM_TOKEN / TELEGRAM_CHAT_ID in .env")
    analyzer = Analyzer(args.pcm, args.room) if args.source == "data" else None
    bot = Bot(tg, analyzer, args.prefix, band=load_margins(args.pcm))
    t = state.topics(args.prefix)
    env = broker_settings(None)
    settings = type(env)(args.host, args.port, args.prefix, env.user, env.password)
    feed = MqttFeed(settings, [t["data"], t["sensors"], t["alerts"]], bot.on_message, role="bot").start()
    stop = threading.Event()
    if not tg.dry_run:
        threading.Thread(target=bot.poll_forever, args=(stop,), daemon=True, name="tg-poll").start()
        LOG.info("listening for /status")
    LOG.info("bot running: alerts from %s, broker %s:%d, prefix %s",
             "guardian/alerts" if analyzer is None else "guardian/data (computed here)",
             args.host, args.port, args.prefix)
    try:
        while True:
            try:
                bot.step()
            except Exception:     # noqa: BLE001 - keep the bot alive on stage
                LOG.exception("error in the alert loop")
            time.sleep(STEP_S)
    except KeyboardInterrupt:
        LOG.info("stopped by user")
    finally:
        stop.set()
        feed.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
