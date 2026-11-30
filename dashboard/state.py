"""Pure helpers of the dashboard and the bot: message buffer, frame, KPIs, countdown, status banner.

Nothing here imports Streamlit or opens a network connection, so every function is unit-tested
(tests/test_dashboard.py). Message formats are those of docs/interfaces.md:

* ``{prefix}/guardian/data`` (ESP32) and ``{prefix}/twin/sensors`` (digital twin, used as a
  fallback when no ESP32 is running) become rows of the common CSV format;
* ``{prefix}/guardian/events`` are kept as a short list;
* ``{prefix}/guardian/alerts`` become :class:`coldroom.alerts.Alert` records.
"""
from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, fields

import numpy as np
import pandas as pd

from coldroom import product
from coldroom.alerts import Alert, time_axis
from coldroom.config import (ALERTS, COLORS, COMMON_COLUMNS, LIMITS, PRODUCT_PROBE, ROOM,
                             SafeTimeConfig)

ROOM_DEFAULT = "room-1"

#: Topic suffixes of docs/interfaces.md 2 (key = message kind).
TOPIC_SUFFIXES = {"data": "guardian/data", "events": "guardian/events",
                  "alerts": "guardian/alerts", "sensors": "twin/sensors"}

# source: docs/interfaces.md 1, compressor_on = 1 if mains present and current > 0.5 A.
COMPRESSOR_ON_A = 0.5
# Choice: the twin feed is a fallback; it is ignored while an ESP32 frame arrived in the last 5 s
# (the firmware sends guardian/data at least once per second of real time in twin mode).
FALLBACK_S = 5.0
# Choice: 20 000 rows = 55 h of 10 s samples, longer than the 48 h twin scenarios.
ROWS_MAX = 20_000
EVENTS_MAX = 200     # choice
ALERTS_MAX = 500     # choice
# Choice: a timestamp more than 1 h before the last one means the publisher was restarted.
RESET_BACK_S = 3600.0

#: Okabe-Ito colours of config.COLORS, by meaning (green normal, orange warning, red fault).
PALETTE = {
    "ok": COLORS["door_open"],            # #009E73 bluish green
    "warning": COLORS["fouled_condenser"],  # #E69F00 orange
    "critical": COLORS["power_cut"],      # #D55E00 vermillion
    "none": COLORS["no_pcm"],             # #999999 grey
    "air": COLORS["normal"],              # #0072B2 blue
    "food": COLORS["refrigerant_leak"],   # #CC79A7 reddish purple
    "evap": COLORS["no_pcm"],             # #999999 grey
    "ambient": COLORS["pcm_6kg"],         # #000000 black
}
#: Text colour readable on each banner colour.
INK = {"ok": "#FFFFFF", "warning": "#000000", "critical": "#FFFFFF", "none": "#FFFFFF"}

#: Plain-language name of each alert type, for the owner.
TYPE_LABELS = {
    "door_alarm": "Door left open",
    "power_cut": "Power cut",
    "safe_time_low": "Safe time running out",
    "power_back": "Power back",
    "maintenance_fouled_condenser": "Dirty condenser",
    "maintenance_refrigerant_leak": "Refrigerant leak",
    "no_cooling": "No cooling",
}
#: Plain-language name of each firmware event (docs/interfaces.md 2.3).
EVENT_LABELS = {
    "power_cut": "Power cut",
    "power_back": "Power back",
    "door_open": "Door opened",
    "door_alarm": "Door open too long",
    "no_cooling": "No cooling",
}
SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
#: Health indicator of the Group 4 brief (Normal / Warning / Fault) per banner level.
HEALTH = {"ok": "Normal", "warning": "Warning", "critical": "Fault", "none": "Waiting for data"}

_ISO = "%Y-%m-%dT%H:%M:%S"
_DATA_FLOATS = ("T_room", "T_evap", "T_cond", "current_A")
_FLAGS = ("door_open", "mains_ok")


# =============== topics and payloads ===============
def topics(prefix: str) -> dict[str, str]:
    """``kind -> full topic`` under ``prefix`` (docs/interfaces.md 2)."""
    return {k: f"{prefix}/{s}" for k, s in TOPIC_SUFFIXES.items()}


def kind_of(topic: str, prefix: str) -> str | None:
    """Message kind (``data``, ``events``, ``alerts``, ``sensors``) of a topic, None if unknown."""
    for k, full in topics(prefix).items():
        if topic == full:
            return k
    return None


def parse_json(payload: bytes | str | Mapping) -> dict | None:
    """Decoded JSON object, or None for anything that is not a JSON object."""
    if isinstance(payload, Mapping):
        return dict(payload)
    try:
        obj = json.loads(payload.decode("utf-8") if isinstance(payload, bytes) else payload)
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None
    return obj if isinstance(obj, dict) else None


def _number(x: object) -> float | None:
    """Finite float of ``x`` (bools refused), else None."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return float(x) if math.isfinite(x) else None


def _flag(x: object) -> int | None:
    """0 / 1 of ``x``, else None."""
    v = _number(x)
    return int(v) if v in (0.0, 1.0) else None


def row_from_payload(kind: str, payload: Mapping) -> dict | None:
    """Common-format row of a ``guardian/data`` or ``twin/sensors`` message; None if invalid.

    ``twin/sensors`` carries no ``compressor_on``: it is derived with the contract rule
    (mains present and current > 0.5 A). ``T_out`` is None when the message has none.
    """
    stamp = payload.get("timestamp" if kind == "data" else "t")
    if not isinstance(stamp, (str, int, float)) or isinstance(stamp, bool):
        return None
    row: dict = {"timestamp": str(stamp)}
    for k in _DATA_FLOATS:
        row[k] = _number(payload.get(k))
    for k in _FLAGS:
        row[k] = _flag(payload.get(k))
    if any(row[k] is None for k in (*_DATA_FLOATS, *_FLAGS)):
        return None
    if kind == "data":
        row["compressor_on"] = _flag(payload.get("compressor_on"))
        if row["compressor_on"] is None:
            return None
        event = payload.get("event", "")
        row["event"] = event if isinstance(event, str) else ""
        room = payload.get("room")
        row["room"] = room if isinstance(room, str) and room else ROOM_DEFAULT
    else:
        row["compressor_on"] = int(row["mains_ok"] == 1 and row["current_A"] > COMPRESSOR_ON_A)
        row["event"] = ""
        row["room"] = ROOM_DEFAULT
    row["T_out"] = _number(payload.get("T_out"))
    return row


def alert_from_payload(payload: Mapping) -> Alert | None:
    """:class:`Alert` of a ``guardian/alerts`` message (docs/schemas/alert.json); None if invalid."""
    names = [f.name for f in fields(Alert)]
    required = names[:12]
    if any(k not in payload for k in required):
        return None
    if not all(isinstance(payload[k], str) for k in ("id", "type", "severity", "time", "room",
                                                     "unit", "message", "action")):
        return None
    if payload["severity"] not in SEVERITY_RANK or payload["type"] not in TYPE_LABELS:
        return None
    num = ("value", "safe_time_min", "safe_time_lo_min", "safe_time_hi_min", "air_safe_time_min")
    if any(payload.get(k) is not None and _number(payload.get(k)) is None for k in num):
        return None
    return Alert(**{k: payload.get(k) for k in names})


def _stamp_seconds(stamp: str) -> float | None:
    """Seconds of a timestamp text (ISO 8601 or seconds since boot); None if unreadable."""
    try:
        return float(stamp)
    except ValueError:
        pass
    try:
        return pd.Timestamp(stamp).timestamp()
    except (ValueError, TypeError):
        return None


def alert_seconds(a: Alert) -> float:
    """Seconds of an alert ``time`` (NaN if unreadable)."""
    s = _stamp_seconds(a.time)
    return float("nan") if s is None else s


# =============== thread-safe buffer ===============
@dataclass
class Snapshot:
    """Copy of the buffer at one instant (safe to use outside the lock)."""

    rows: list[dict]
    events: list[dict]
    alerts: list[Alert]
    source: str               # "esp32", "twin" or "none"
    n_messages: int
    last_message_age_s: float | None
    generation: int           # changes when the buffer is cleared (new recording)
    pcm_kg: float | None = None   # ice load announced by the alert engine (extra record field)


class Buffer:
    """Messages received by the background MQTT thread, read by the UI thread.

    Every method takes the lock, so the paho network thread and Streamlit never see a half
    written state. ``twin/sensors`` rows are a fallback: ignored while ``guardian/data`` (the
    ESP32) arrived in the last :data:`FALLBACK_S` seconds. A timestamp more than
    :data:`RESET_BACK_S` before the last one starts a new recording (publisher restarted).
    """

    def __init__(self, maxlen: int = ROWS_MAX, clock: Callable[[], float] = time.monotonic) -> None:
        """``clock`` (seconds) is injectable for tests."""
        self._lock = threading.Lock()
        self._clock = clock
        self._rows: deque[dict] = deque(maxlen=maxlen)
        self._events: deque[dict] = deque(maxlen=EVENTS_MAX)
        self._alerts: dict[str, Alert] = {}
        self._last_esp32 = -float("inf")
        self._last_msg: float | None = None
        self._last_s: float | None = None
        self._n = 0
        self._generation = 0
        self._has_twin = False
        self._pcm_kg: float | None = None

    def add(self, kind: str | None, payload: Mapping) -> bool:
        """Store one decoded message of ``kind``; False when it is ignored or invalid."""
        if kind in ("data", "sensors"):
            row = row_from_payload(kind, payload)
            return row is not None and self._add_row(kind, row)
        with self._lock:
            if kind == "events":
                if not isinstance(payload.get("event"), str):
                    return False
                self._events.append(dict(payload))
            elif kind == "alerts":
                a = alert_from_payload(payload)
                if a is None:
                    return False
                if a.id not in self._alerts and len(self._alerts) >= ALERTS_MAX:
                    self._alerts.pop(next(iter(self._alerts)))
                self._alerts[a.id] = a
                kg = _number(payload.get("pcm_kg"))
                if kg is not None and kg >= 0:
                    self._pcm_kg = kg
            else:
                return False
            self._touch()
            return True

    def add_message(self, kind: str | None, payload: bytes | str | Mapping) -> bool:
        """:meth:`add` for a raw MQTT payload (JSON); False if it does not decode."""
        obj = parse_json(payload)
        return obj is not None and self.add(kind, obj)

    def _touch(self) -> None:
        self._n += 1
        self._last_msg = self._clock()

    def _add_row(self, kind: str, row: dict) -> bool:
        now = self._clock()
        with self._lock:
            if kind == "sensors" and now - self._last_esp32 < FALLBACK_S:
                return False
            s = _stamp_seconds(row["timestamp"])
            if s is None:
                return False
            if self._last_s is not None and s < self._last_s - RESET_BACK_S:
                self._clear()
            self._rows.append(row)
            self._last_s = s if self._last_s is None else max(s, self._last_s)
            if kind == "data":
                self._last_esp32 = now
            else:
                self._has_twin = True
            self._touch()
            return True

    def _clear(self) -> None:
        self._rows.clear()
        self._events.clear()
        self._alerts.clear()
        self._last_s = None
        self._generation += 1

    def clear(self) -> None:
        """Forget everything (new recording)."""
        with self._lock:
            self._clear()

    def snapshot(self) -> Snapshot:
        """Copy of the current content."""
        now = self._clock()
        with self._lock:
            if now - self._last_esp32 < FALLBACK_S:
                source = "esp32"
            else:
                source = "twin" if self._has_twin else "none"
            age = None if self._last_msg is None else now - self._last_msg
            return Snapshot(list(self._rows), list(self._events), list(self._alerts.values()),
                            source, self._n, age, self._generation, self._pcm_kg)


# =============== frame ===============
def to_frame(rows: Sequence[Mapping]) -> pd.DataFrame:
    """Common-format frame of buffered rows: parsed timestamps, sorted, one row per timestamp.

    ``timestamp`` becomes datetime for ISO texts, float seconds for seconds since boot.
    ``T_out`` is kept only if at least one row has it.
    """
    cols = list(COMMON_COLUMNS) + ["T_out", "room"]
    df = pd.DataFrame(list(rows), columns=cols)
    if df.empty:
        return df.drop(columns=["T_out"])
    num = pd.to_numeric(df["timestamp"], errors="coerce")
    if num.notna().all():
        df["timestamp"] = num.astype(float)
    else:
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce", format="ISO8601")
    df = df[df["timestamp"].notna()]
    df = df.drop_duplicates("timestamp", keep="last").sort_values("timestamp").reset_index(drop=True)
    for c in ("door_open", "compressor_on", "mains_ok"):
        df[c] = df[c].astype(int)
    for c in ("T_room", "T_evap", "T_cond", "current_A"):
        df[c] = df[c].astype(float)
    df["event"] = df["event"].fillna("").astype(str)
    if df["T_out"].notna().any():
        df["T_out"] = df["T_out"].astype(float)
    else:
        df = df.drop(columns=["T_out"])
    return df


def stamps(df: pd.DataFrame) -> pd.Series:
    """Timestamps of ``df`` as datetimes (seconds since boot shown from the epoch)."""
    ts = df["timestamp"]
    if pd.api.types.is_numeric_dtype(ts):
        return pd.to_datetime(ts.astype(float), unit="s")
    return pd.to_datetime(ts)


# =============== KPIs ===============
def food_series(df: pd.DataFrame) -> np.ndarray:
    """Virtual food probe (:func:`coldroom.product.product_estimate`) over ``df``."""
    t, _ = time_axis(df)
    return product.product_estimate(t, df["T_room"].to_numpy(dtype=float), PRODUCT_PROBE.tau_p_s)


@dataclass(frozen=True)
class Kpis:
    """Values of the KPI tiles (last row of the recording)."""

    time: pd.Timestamp
    T_room: float
    T_food: float
    T_evap: float
    T_out: float | None
    compressor_on: bool
    current_A: float
    door_open: bool
    door_open_min: float
    mains_ok: bool


def _run_start(flag: np.ndarray) -> int:
    """First row of the run of True that ends at the last row (len if the last row is False)."""
    f = np.asarray(flag, dtype=bool)
    if len(f) == 0 or not f[-1]:
        return len(f)
    off = np.flatnonzero(~f)
    return int(off[-1]) + 1 if len(off) else 0


def kpis(df: pd.DataFrame) -> Kpis | None:
    """KPI values of the last row; None for an empty frame."""
    if df.empty:
        return None
    last, ts = df.iloc[-1], stamps(df)
    door = df["door_open"].to_numpy() > 0
    a = _run_start(door)
    door_min = (ts.iloc[-1] - ts.iloc[a]).total_seconds() / 60.0 if a < len(df) else 0.0
    t_out = None
    if "T_out" in df and pd.notna(last.get("T_out")):
        t_out = float(last["T_out"])
    return Kpis(time=ts.iloc[-1], T_room=float(last["T_room"]), T_food=float(food_series(df)[-1]),
                T_evap=float(last["T_evap"]), T_out=t_out, compressor_on=bool(last["compressor_on"]),
                current_A=float(last["current_A"]), door_open=bool(door[-1]),
                door_open_min=door_min, mains_ok=bool(last["mains_ok"]))


def temp_level(T: float) -> str:
    """``ok`` up to the top of the thermostat band, ``warning`` above, ``critical`` above 8 degC."""
    if T > LIMITS.T_high:
        return "critical"
    return "warning" if T > ROOM.T_set + ROOM.band else "ok"


# =============== formatting ===============
def fmt_clock(ts: pd.Timestamp) -> str:
    """``HH:MM`` (seconds dropped, i.e. rounded down: the safe side for a "safe until")."""
    return pd.Timestamp(ts).strftime("%H:%M")


def fmt_duration(minutes: float) -> str:
    """``2 h 40 min`` (format of the Group 4 brief)."""
    h, m = divmod(int(round(max(minutes, 0.0))), 60)
    return f"{h} h {m} min" if h else f"{m} min"


# =============== power-cut countdown ===============
@dataclass(frozen=True)
class Countdown:
    """State of the safe-time countdown during a power cut.

    ``state``: ``estimating`` (the 10 min forecast window is not complete yet), ``active``
    (``safe_until`` known) or ``no_estimate`` (the forecast could not be made; ``message`` says why).
    ``basis``: ``food`` (virtual product probe reaches 8 degC) or ``air`` (fallback).

    ``safe_until`` is the headline: the LOWER end of the validated range (forecast - margin_lo)
    when the record has one, else the point forecast. ``expected_until`` is the point forecast.
    ``lo_until`` / ``hi_until`` are the range (None when not validated). ``ambient_probe`` is
    False when the recording has no outside temperature (the forecast then assumes 25 degC).
    ``history_h`` is the normal running recorded before the cut (first row to cut start), in hours.
    """

    state: str
    cut_start: pd.Timestamp
    now: pd.Timestamp
    ready_at: pd.Timestamp
    safe_until: pd.Timestamp | None = None
    lo_until: pd.Timestamp | None = None
    hi_until: pd.Timestamp | None = None
    minutes_left: float | None = None
    basis: str = "food"
    message: str = ""
    expected_until: pd.Timestamp | None = None
    ambient_probe: bool = True
    history_h: float = 0.0


#: Shown when no power_cut record exists after the forecast window (team wording pending).
NO_ESTIMATE = "The safe time cannot be estimated yet. Keep the door closed."


def has_ambient(df: pd.DataFrame) -> bool:
    """True when the last row has an outside temperature (4th probe)."""
    return "T_out" in df and not df.empty and bool(pd.notna(df["T_out"].iloc[-1]))


def countdown(df: pd.DataFrame, alerts: Iterable[Alert],
              window_min: float = SafeTimeConfig().window_min,
              missing_message: str = NO_ESTIMATE) -> Countdown | None:
    """Countdown of the cut in progress at the last row of ``df``; None when the mains are on.

    The safe time is that of the ``power_cut`` alert (or ``safe_time_low``) of this cut, i.e. the
    record whose ``cut_start`` is the first row without mains; ``safe_time_*`` count from it.
    The first matching record of ``alerts`` wins (pass received records first, see
    :func:`merge_alerts`). ``missing_message`` is used when the window is over and no record exists.
    """
    if df.empty or int(df["mains_ok"].iloc[-1]) != 0:
        return None
    ts = stamps(df)
    a = _run_start(df["mains_ok"].to_numpy() < 1)
    start, now = ts.iloc[a], ts.iloc[-1]
    ready = start + pd.Timedelta(minutes=window_min)
    probe = has_ambient(df)
    hist = (start - ts.iloc[0]).total_seconds() / 3600.0
    if pd.api.types.is_numeric_dtype(df["timestamp"]):
        key = f"{float(df['timestamp'].iloc[a]):.0f}"
    else:
        key = start.strftime(_ISO)
    mine = [x for x in alerts if x.cut_start == key and x.type in ("power_cut", "safe_time_low")]
    mine.sort(key=lambda x: x.type != "power_cut")
    if not mine:
        if now < ready:
            return Countdown("estimating", start, now, ready, ambient_probe=probe, history_h=hist)
        return Countdown("no_estimate", start, now, ready, message=missing_message, ambient_probe=probe,
                         history_h=hist)
    al = mine[0]
    if al.safe_time_min is None:
        return Countdown("no_estimate", start, now, ready, message=al.message, ambient_probe=probe,
                         history_h=hist)
    expected = start + pd.Timedelta(minutes=al.safe_time_min)
    air_only = al.air_safe_time_min is not None and al.air_safe_time_min == al.safe_time_min
    lo = hi = None
    if not air_only and al.safe_time_lo_min is not None and al.safe_time_hi_min is not None:
        lo = start + pd.Timedelta(minutes=al.safe_time_lo_min)
        hi = start + pd.Timedelta(minutes=al.safe_time_hi_min)
    until = lo if lo is not None else expected
    return Countdown("active", start, now, ready, until, lo, hi, (until - now).total_seconds() / 60.0,
                     "air" if air_only else "food", al.message, expected, probe, hist)


def describe_countdown(cd: Countdown, band_label: str | None = None, warning: str | None = None) -> str:
    """One-paragraph text of a countdown (Telegram /status and the screen reader text).

    ``band_label``: how the range was validated (``Band.label()``), added after the range;
    ``warning``: added at the end when the range does not apply (``Band.range_texts``).
    """
    since = f"Power cut since {fmt_clock(cd.cut_start)}."
    if cd.state == "estimating":
        return f"{since} Estimating the safe time (ready at {fmt_clock(cd.ready_at)}). Keep the door closed."
    if cd.state == "no_estimate":
        return f"{since} {cd.message}"
    what = "Food" if cd.basis == "food" else "Room air"
    text = f"{since} {what} safe until {fmt_clock(cd.safe_until)}"
    if cd.lo_until is not None and cd.expected_until is not None:
        text += f" (expected {fmt_clock(cd.expected_until)}"
        text += f"; {band_label})" if band_label else ")"
    elif band_label:
        text += f" ({band_label})"
    left = cd.minutes_left or 0.0
    text += f", {fmt_duration(left)} left." if left > 0 else ", safe time is over."
    text += " Keep the door closed."
    return f"{text} {warning}" if warning else text


# =============== status banner ===============
@dataclass(frozen=True)
class Banner:
    """Status banner: ``level`` (ok, warning, critical, none), health word, text, colours."""

    level: str
    title: str
    text: str
    color: str
    ink: str = "#FFFFFF"
    health: str = "Normal"


def _banner(level: str, title: str, text: str) -> Banner:
    return Banner(level, title, text, PALETTE[level], INK[level], HEALTH[level])


def banner(df: pd.DataFrame, alerts: Iterable[Alert]) -> Banner:
    """Status of the room at the last row.

    Red during a power cut (mains off), else the most severe active alert: ``door_alarm``,
    ``no_cooling`` and ``power_back`` stay active for the 15 min of the de-duplication rule
    (docs/interfaces.md 2.4), maintenance alerts until the end of the recording (the fault stays
    until it is fixed). A door open longer than the door alarm delay is orange even before the
    alert arrives.
    """
    if df.empty:
        return _banner("none", "Waiting for data", "No reading received yet.")
    ts = stamps(df)
    now = ts.iloc[-1]
    if int(df["mains_ok"].iloc[-1]) == 0:
        start = ts.iloc[_run_start(df["mains_ok"].to_numpy() < 1)]
        return _banner("critical", "Power cut",
                       f"Power cut since {fmt_clock(start)}. Keep the door closed.")
    numeric = pd.api.types.is_numeric_dtype(df["timestamp"])
    now_s = float(df["timestamp"].iloc[-1]) if numeric else now.timestamp()
    active: list[Alert] = []
    for a in alerts:
        age = now_s - alert_seconds(a)
        if not age >= 0:
            continue
        if a.type.startswith("maintenance_") or (
                a.type in ("door_alarm", "no_cooling", "power_back") and age < ALERTS.dedup_s):
            active.append(a)
    k = kpis(df)
    if k.door_open and k.door_open_min * 60.0 >= ALERTS.door_alarm_s and not any(
            a.type == "door_alarm" for a in active):
        return _banner("warning", "Door open",
                       f"The door has been open for {k.door_open_min:.0f} minutes. Please close the door.")
    if active:
        top = max(active, key=lambda a: (SEVERITY_RANK[a.severity], alert_seconds(a)))
        level = {"critical": "critical", "warning": "warning"}.get(top.severity, "ok")
        return _banner(level, TYPE_LABELS[top.type], top.message)
    return _banner("ok", "Normal", f"The cold room is working normally. Room air {k.T_room:.1f} °C.")


# =============== alert feed ===============
def alert_rows(alerts: Iterable[Alert]) -> list[dict]:
    """Rows of the alert feed, newest first: day, time, severity, type, message, action."""
    out = []
    for a in sorted(alerts, key=alert_seconds, reverse=True):
        try:
            t = pd.Timestamp(a.time)
            day, clock = t.strftime("%d %b"), fmt_clock(t)
        except (ValueError, TypeError):
            day, clock = "", a.time
        out.append({"Day": day, "Time": clock, "Severity": a.severity,
                    "Type": TYPE_LABELS.get(a.type, a.type), "Message": a.message, "What to do": a.action})
    return out


def merge_alerts(computed: Iterable[Alert], received: Iterable[Alert]) -> list[Alert]:
    """One record per id, sorted by time; a RECEIVED record (alert engine) replaces a computed one.

    Received records come first among equal times, so :func:`countdown` and the feed pick the
    engine's record when both exist.
    """
    by_id: dict[str, Alert] = {}
    for a in received:
        by_id[a.id] = a
    for a in computed:
        by_id.setdefault(a.id, a)
    rec_ids = {a.id for a in received}
    return sorted(by_id.values(), key=lambda a: (alert_seconds(a), a.id not in rec_ids))


def replace_by_id(sent: list[Alert], records: Iterable[Alert]) -> list[Alert]:
    """``sent`` with every record whose id is in ``records`` replaced by that record (in place)."""
    by_id = {a.id: a for a in records}
    for i, a in enumerate(sent):
        if a.id in by_id:
            sent[i] = by_id[a.id]
    return sent


def event_rows(df: pd.DataFrame, events: Iterable[Mapping] = (), limit: int = 10) -> list[dict]:
    """Recent events, newest first: the ``event`` column of the rows plus ``guardian/events`` messages.

    The same event seen in both (same time and name) is listed once.
    """
    seen: dict[tuple[str, str], dict] = {}
    if not df.empty:
        ts = stamps(df)
        for i in np.flatnonzero(df["event"].astype(str).to_numpy() != ""):
            for name in str(df["event"].iloc[i]).split("|"):
                t = ts.iloc[i]
                seen[(t.strftime(_ISO), name)] = {"t": t, "Event": EVENT_LABELS.get(name, name),
                                                  "Room air (°C)": round(float(df["T_room"].iloc[i]), 1)}
    for e in events:
        try:
            t = pd.Timestamp(str(e.get("timestamp")))
        except (ValueError, TypeError):
            continue
        name = str(e.get("event"))
        T = _number(e.get("T_room"))
        seen.setdefault((t.strftime(_ISO), name), {"t": t, "Event": EVENT_LABELS.get(name, name),
                                                   "Room air (°C)": None if T is None else round(T, 1)})
    rows = sorted(seen.values(), key=lambda r: r["t"], reverse=True)[:limit]
    return [{"Day": r["t"].strftime("%d %b"), "Time": fmt_clock(r["t"]),
             **{k: v for k, v in r.items() if k != "t"}} for r in rows]

