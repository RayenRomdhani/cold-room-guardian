"""Derived state of the room for the web live view (``{prefix}/guardian/state``, docs/interfaces.md 2.5).

The web page (dashboard/web/) does no analysis: Python stays the single brain. On every data
frame the alert engine (and serve.py in replay mode) calls :func:`build_state` with the rows it
holds and the alert records it computed, and publishes one compact JSON message (at most 1/s,
QoS 0, docs/schemas/state.json): status and a plain headline, the latest readings, the power-cut
forecast, the last alerts and, every 30 s or on request, a 6 h trace sampled once per minute.

Everything is taken from :mod:`dashboard.state` (KPIs, countdown, banner) and
:mod:`dashboard.analysis` (coverage of the tested range, short-history and no-ambient warnings);
this module only chooses the words and the shape of the message.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence

import numpy as np
import pandas as pd

from coldroom.alerts import Alert
from coldroom.config import LIMITS, ROOM
from dashboard import state
from dashboard.analysis import Band, no_ambient_warning

SCHEMA_VERSION = 1
#: Choice: a room with no frame for 20 s is shown as stale (the device sends at least every 10 s).
STALE_S = 20.0
#: Choice: 6 h of trace, one point per minute (about 360 points, a few kB).
HISTORY_H = 6.0
HISTORY_STEP_S = 60
#: Choice: the history is re-sent every 30 s of real time (the page appends live points between).
HISTORY_EVERY_S = 30.0
ALERTS_SHOWN = 10
_ISO = "%Y-%m-%dT%H:%M:%S"

#: Topic suffixes added in docs/interfaces.md v1.4 (kept apart from state.TOPIC_SUFFIXES, the
#: topics the Streamlit dashboard and the bot subscribe to).
STATE_SUFFIX = "guardian/state"
REQUEST_SUFFIX = "guardian/state/request"


def state_topic(prefix: str) -> str:
    """``{prefix}/guardian/state``."""
    return f"{prefix}/{STATE_SUFFIX}"


def request_topic(prefix: str) -> str:
    """``{prefix}/guardian/state/request``: any message asks for the 6 h history in the next state."""
    return f"{prefix}/{REQUEST_SUFFIX}"

#: Owner headline per alert type shown by the banner (status, headline).
HEADLINES = {
    "door_alarm": ("warning", "Door left open. Close it."),
    "no_cooling": ("alarm", "The room is not cooling. Call the technician."),
    "maintenance_fouled_condenser": ("warning", "Food is safe. The condenser needs cleaning."),
    "maintenance_refrigerant_leak": ("warning", "Food is safe. Ask a technician to check for a leak."),
}


def _iso(ts: pd.Timestamp | None) -> str | None:
    return None if ts is None else pd.Timestamp(ts).strftime(_ISO)


def _r(x: float | None, nd: int = 1) -> float | None:
    if x is None or not math.isfinite(float(x)):
        return None
    return round(float(x), nd)


def _minutes(a: pd.Timestamp | None, start: pd.Timestamp) -> float | None:
    return None if a is None else _r((a - start).total_seconds() / 60.0, 1)


def room_name(room: str) -> str:
    """``room-1`` -> ``Room 1`` (anything else unchanged)."""
    return f"Room {room[5:]}" if room.startswith("room-") and room[5:] else room


def coverage_sentence(band: Band) -> str:
    """How the range was validated, as a sentence (from :class:`Band`)."""
    if not band.validated:
        return f"Range not tested for {band.m_ice:g} kg of ice packs."
    if band.covered is not None and band.n:
        return f"Covered {band.covered} of {band.n} test cuts."
    return "Range measured on test cuts."


# =============== alerts ===============
def _food_peak(df: pd.DataFrame, food: np.ndarray, a: Alert) -> float | None:
    """Highest food estimate between the cut start and the alert time (None if not in ``df``)."""
    if not a.cut_start:
        return None
    try:
        ts = state.stamps(df)
        t0, t1 = pd.Timestamp(a.cut_start), pd.Timestamp(a.time)
    except (ValueError, TypeError):
        return None
    m = ((ts >= t0) & (ts <= t1)).to_numpy()
    return float(np.nanmax(food[m])) if m.any() else None


def summary(a: Alert, df: pd.DataFrame | None = None, food: np.ndarray | None = None) -> str:
    """Short owner line of an alert for the history list (the full message stays in ``message``)."""
    t = a.type
    if t == "power_cut":
        if a.safe_time_min is None or a.cut_start is None:
            return "Power cut. Safe time not available."
        mins = a.safe_time_lo_min if a.safe_time_lo_min is not None else a.safe_time_min
        if not math.isfinite(mins):
            return "Power cut. Food stays safe for many hours."
        until = pd.Timestamp(a.cut_start) + pd.Timedelta(minutes=mins)
        return f"Power cut. Food safe until {state.fmt_clock(until)}."
    if t == "safe_time_low":
        return f"About {a.value:.0f} min of safe time left." if a.value is not None else "Safe time running out."
    if t == "power_back":
        text = "Power back"
        if a.cut_start:
            try:
                mins = (pd.Timestamp(a.time) - pd.Timestamp(a.cut_start)).total_seconds() / 60.0
                text += f" after {state.fmt_duration(mins)}"
            except (ValueError, TypeError):
                pass
        peak = _food_peak(df, food, a) if df is not None and food is not None and len(df) else None
        if peak is not None:
            return f"{text}, food reached {peak:.1f} °C."
        return f"{text}, air reached {a.value:.1f} °C." if a.value is not None else f"{text}."
    if t == "door_alarm":
        return "Door left open for more than 2 min."
    if t == "no_cooling":
        return "Power on but the compressor is not cooling."
    if t == "maintenance_fouled_condenser":
        return (f"Compressor runs {a.value:.0f} % longer than normal. Clean the condenser."
                if a.value is not None else "Compressor runs longer than normal. Clean the condenser.")
    if t == "maintenance_refrigerant_leak":
        return "Room cools more slowly than normal. Possible refrigerant leak."
    return state.TYPE_LABELS.get(t, t)


def alert_items(alerts: Iterable[Alert], df: pd.DataFrame | None = None,
                food: np.ndarray | None = None, n: int = ALERTS_SHOWN) -> list[dict]:
    """The ``n`` most recent alerts, newest first, in the compact form of the state message."""
    recent = sorted(alerts, key=state.alert_seconds, reverse=True)[:n]
    return [{"id": a.id, "time": a.time, "type": a.type, "severity": a.severity,
             "message": a.message, "summary": summary(a, df, food)} for a in recent]


# =============== history ===============
def history(df: pd.DataFrame, food: np.ndarray | None = None, hours: float = HISTORY_H,
            step_s: int = HISTORY_STEP_S) -> dict | None:
    """Last ``hours`` of air, food and mains, averaged per ``step_s`` (offsets in s from ``t0``)."""
    if df.empty:
        return None
    ts = state.stamps(df).reset_index(drop=True)
    food = state.food_series(df) if food is None else food
    frame = pd.DataFrame({"air": df["T_room"].to_numpy(dtype=float), "food": food,
                          "mains": df["mains_ok"].to_numpy(dtype=float)}, index=pd.DatetimeIndex(ts))
    frame = frame[frame.index >= ts.iloc[-1] - pd.Timedelta(hours=hours)]
    g = frame.resample(f"{int(step_s)}s").agg({"air": "mean", "food": "mean", "mains": "min"}).dropna()
    if g.empty:
        return None
    t0 = g.index[0]
    return {"t0": _iso(t0), "step_s": int(step_s),
            "t": [int((t - t0).total_seconds()) for t in g.index],
            "air": [round(float(x), 2) for x in g["air"]],
            "food": [round(float(x), 2) for x in g["food"]],
            "mains": [int(x) for x in g["mains"]]}


# =============== cut ===============
def cut_block(df: pd.DataFrame, alerts: Sequence[Alert], band: Band, pcm_kg: float,
              ambient_warning: Callable[[], str] = no_ambient_warning) -> dict | None:
    """Power-cut forecast of :func:`dashboard.state.countdown`; None while the mains are on."""
    cd = state.countdown(df, alerts)
    if cd is None:
        return None
    label, warn = band.range_texts(cd.history_h)
    show_band = cd.state == "active" and cd.basis == "food"
    s = cd.cut_start
    return {
        "state": cd.state,
        "basis": cd.basis,
        "cut_start": _iso(s),
        "ready_at": _iso(cd.ready_at),
        "safe_until": _iso(cd.safe_until),
        "expected": _iso(cd.expected_until),
        "lo_until": _iso(cd.lo_until),
        "hi_until": _iso(cd.hi_until),
        "safe_until_min": _minutes(cd.safe_until, s),
        "expected_min": _minutes(cd.expected_until, s),
        "lo_min": _minutes(cd.lo_until, s),
        "hi_min": _minutes(cd.hi_until, s),
        "elapsed_min": _minutes(cd.now, s),
        "minutes_left": _r(cd.minutes_left, 1),
        "coverage": coverage_sentence(band) if show_band and label is not None else None,
        "history_warning": warn if show_band else None,
        "ambient_warning": None if cd.ambient_probe else ambient_warning(),
        "pcm_kg": float(pcm_kg),
        "message": cd.message if cd.state == "no_estimate" else "",
    }


# =============== headline ===============
_TITLE_TO_TYPE = {v: k for k, v in state.TYPE_LABELS.items()}


def _cooling_detail(k: state.Kpis) -> str:
    air = f"Air {k.T_room:.1f} °C"
    if k.door_open:
        return f"{air}, door open for {state.fmt_duration(k.door_open_min)}."
    lo, hi = ROOM.T_set - ROOM.band, ROOM.T_set + ROOM.band
    if k.T_room > hi:
        return (f"{air}, cooling back to the {lo:g} to {hi:g} °C target." if k.compressor_on
                else f"{air}, above the {lo:g} to {hi:g} °C target.")
    return f"{air}, cooling normally."


def headline(df: pd.DataFrame, alerts: Sequence[Alert], k: state.Kpis, cut: dict | None,
             food: np.ndarray) -> tuple[str, str, str]:
    """``(status, headline, detail)`` of the last row (status: normal, warning or alarm)."""
    if cut is not None:
        since = f"Power cut since {state.fmt_clock(pd.Timestamp(cut['cut_start']))}. Keep the door closed."
        if cut["state"] == "estimating":
            return "alarm", since, (f"Working out how long the food stays safe. "
                                    f"Ready at {state.fmt_clock(pd.Timestamp(cut['ready_at']))}.")
        if cut["state"] == "no_estimate":
            return "alarm", since, "The safe time cannot be worked out yet. Check the food with a probe."
        what = "Food" if cut["basis"] == "food" else "Room air"
        left = cut["minutes_left"] or 0.0
        until = state.fmt_clock(pd.Timestamp(cut["safe_until"]))
        if left <= 0:
            return "alarm", since, f"{what} passed the safe time at {until}. Check the food before selling it."
        return "alarm", since, f"{state.fmt_duration(left)} of safe time left for the {what.lower()}."
    if k.T_food > LIMITS.T_high:
        return "alarm", f"Food is above {LIMITS.T_high:g} °C.", (
            f"Estimated food {k.T_food:.1f} °C, air {k.T_room:.1f} °C. Check the food with a probe.")
    b = state.banner(df, alerts)
    kind = _TITLE_TO_TYPE.get(b.title)
    if b.title == "Door open":
        return "warning", "Door open. Close it.", _cooling_detail(k)
    if kind == "power_back":
        back = next((a for a in sorted(alerts, key=state.alert_seconds, reverse=True)
                     if a.type == "power_back"), None)
        peak = _food_peak(df, food, back) if back is not None else None
        line = summary(back, df, food) if back is not None else "Power back."
        if peak is not None and peak > LIMITS.T_high:
            return "warning", "Power is back. Food went above 8 °C.", line
        return "normal", "Power is back. Food is safe.", f"{line[:-1]}. Check that the room cools down."
    if kind in HEADLINES:
        status, text = HEADLINES[kind]
        return status, text, _cooling_detail(k)
    if b.level == "critical":
        return "alarm", b.title + ".", b.text
    if b.level == "warning":
        return "warning", b.title + ".", b.text
    return "normal", "Food is safe.", _cooling_detail(k)


# =============== message ===============
def room_limits() -> dict:
    """Thermostat target band and the food limit (degC), so the page draws the room's own values."""
    return {"band_lo": float(ROOM.T_set - ROOM.band), "band_hi": float(ROOM.T_set + ROOM.band),
            "limit": float(LIMITS.T_high)}


def waiting_state(room: str = state.ROOM_DEFAULT, source: str = "none") -> dict:
    """State before the first reading."""
    return {"v": SCHEMA_VERSION, "timestamp": None, "room": room, "room_name": room_name(room),
            "source": source, "status": "stale", "stale_reason": "no_data",
            "headline": "Waiting for the first reading.",
            "detail": "Start the device or the digital twin.", "age_s": None,
            "readings": None, "cut": None, "alerts": [], "history": None, "limits": room_limits()}


def build_state(df: pd.DataFrame, alerts: Sequence[Alert], *, band: Band, pcm_kg: float,
                room: str | None = None, age_s: float | None = 0.0, source: str = "twin",
                with_history: bool = False, stale_s: float = STALE_S,
                ambient_warning: Callable[[], str] = no_ambient_warning) -> dict:
    """The ``guardian/state`` message for the recording ``df`` and its alert records.

    ``age_s``: real seconds since the last frame was received; above ``stale_s`` the status is
    ``stale`` (the readings are still sent, the page greys them). ``with_history`` adds the 6 h
    trace (:func:`history`).
    """
    if room is None:
        room = (df["room"].iloc[-1] if "room" in df and len(df) and isinstance(df["room"].iloc[-1], str)
                else state.ROOM_DEFAULT)
    k = state.kpis(df)
    if k is None:
        return waiting_state(room, source)
    food = state.food_series(df)
    cut = cut_block(df, alerts, band, pcm_kg, ambient_warning)
    status, head, detail = headline(df, alerts, k, cut, food)
    stale_reason = None
    if age_s is not None and age_s > stale_s:
        status, stale_reason = "stale", "no_frame"
        head = f"No reading for {state.fmt_duration(age_s / 60.0) if age_s >= 120 else f'{age_s:.0f} s'}. Check the device."
        detail = f"Last values from {state.fmt_clock(k.time)} are shown in grey. Check its power and Wi-Fi."
    readings = {"T_room": _r(k.T_room, 2), "T_food": _r(k.T_food, 2), "T_evap": _r(k.T_evap, 2),
                "T_cond": _r(float(df["T_cond"].iloc[-1]), 2), "T_out": _r(k.T_out, 2),
                "door_open": k.door_open, "door_open_min": _r(k.door_open_min, 1),
                "mains_ok": k.mains_ok, "compressor_on": k.compressor_on, "current_A": _r(k.current_A, 2)}
    return {"v": SCHEMA_VERSION, "timestamp": _iso(k.time), "room": room, "room_name": room_name(room),
            "source": source, "status": status, "stale_reason": stale_reason, "headline": head,
            "detail": detail, "age_s": _r(age_s, 1), "readings": readings, "cut": cut,
            "alerts": alert_items(alerts, df, food),
            "history": history(df, food) if with_history else None, "limits": room_limits()}
