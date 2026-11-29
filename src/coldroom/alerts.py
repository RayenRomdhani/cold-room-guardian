"""Contract alerts (docs/interfaces.md 2.4) from a recording, detection events and a safe-time forecast.

Sources of alerts:

* the sensors of the common CSV: ``mains_ok`` runs give ``power_cut`` / ``safe_time_low`` /
  ``power_back``, the door contact gives ``door_alarm``, mains on + compressor off + warm room
  gives ``no_cooling`` (definitions of docs/interfaces.md 2.3);
* the detection rules of :mod:`coldroom.detection` (``run_pipeline`` events ``(rule, t_s)``),
  mapped to the contract vocabulary by :data:`RULE_TO_TYPE`. A rule whose situation is already
  read from a sensor column (door contact, mains) is not mapped again, so the sensor alert (with
  its safe time) is the only one;
* the safe-time forecast :func:`coldroom.safetime.forecast` (``Mc_min``, ``M2_lo_min``,
  ``M2_hi_min``, ``status``), computed here from the history before the cut, or passed in.

Message wording: the Group 4 brief (Dashboard and Telegram Alerts, Step 2, written in English),
with the key value filled in. Types or variants the brief has no message for are listed in
:data:`PENDING_WORDING` ("team wording pending").
"""
from __future__ import annotations

import math
import warnings
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from coldroom import safetime as st
from coldroom.config import ALERTS, ROOM, AlertConfig, SafeTimeConfig

#: Severity per type, fixed by docs/interfaces.md 2.4.
SEVERITY: dict[str, str] = {
    "power_cut": "critical", "no_cooling": "critical", "safe_time_low": "critical",
    "door_alarm": "warning", "maintenance_fouled_condenser": "warning",
    "maintenance_refrigerant_leak": "warning", "power_back": "info",
}

#: Detection rule name (coldroom.detection) -> contract alert type. Rules not listed (e.g. the
#: Isolation Forest ``iforest``, which names no fault) raise no alert.
RULE_TO_TYPE: dict[str, str] = {
    "fouled_condenser": "maintenance_fouled_condenser",
    "refrigerant_leak": "maintenance_refrigerant_leak",
    "door_open": "door_alarm",
    "power_cut": "power_cut",
}

#: Message per type. Wording of the Group 4 brief (Step 2 table), key values as placeholders.
MESSAGES: dict[str, str] = {
    "door_alarm": "Warning: cold room door open for {minutes:.0f} minutes. "
                  "Current temperature: {T:.1f} °C. Please close the door.",
    "power_cut": "Power cut detected at {clock}. Estimated safe time: {safe}. Keep the door closed.",
    "safe_time_low": "Warning: about {left:.0f} minutes of safe time left. Move the most sensitive "
                     "products to another cold storage if possible.",
    "power_back": "Power is back at {clock}. Restarting equipment step by step. "
                  "Maximum temperature reached: {T:.1f} °C.",
    "maintenance_fouled_condenser": "Maintenance alert: the compressor is running {longer} than "
                                    "normal. Possible dirty condenser. Please clean the condenser coil.",
    # team wording pending: the Group 4 brief has no refrigerant-leak message.
    "maintenance_refrigerant_leak": "Maintenance alert: the cold room is cooling more slowly than "
                                    "normal. Possible refrigerant leak. Please contact a technician.",
    "no_cooling": "Urgent: power is present but the compressor is not cooling. Temperature rising. "
                  "Contact a technician.",
}

#: Power cut whose safe time cannot be estimated (no history, too few samples).
#: team wording pending: the Group 4 brief only has the message with an estimate.
POWER_CUT_NO_ESTIMATE = ("Power cut detected at {clock}. Safe time cannot be estimated yet. "
                         "Keep the door closed.")

#: The one thing to do, taken from the brief's message where it has one.
ACTIONS: dict[str, str] = {
    "door_alarm": "Close the door.",
    "power_cut": "Keep the door closed.",
    "safe_time_low": "Move the most sensitive products to another cold storage if possible.",
    "power_back": "Check that the room temperature goes back down.",   # team wording pending
    "maintenance_fouled_condenser": "Clean the condenser coil.",
    "maintenance_refrigerant_leak": "Contact a technician.",           # team wording pending
    "no_cooling": "Contact a technician.",
}

#: Texts written here because the Group 4 brief has none ("team wording pending").
PENDING_WORDING = ("MESSAGES['maintenance_refrigerant_leak']", "POWER_CUT_NO_ESTIMATE",
                   "safe time 'more than N h'", "ACTIONS['power_back']",
                   "ACTIONS['maintenance_refrigerant_leak']")


@dataclass(frozen=True)
class Alert:
    """One alert record of the contract (docs/schemas/alert.json)."""

    id: str
    type: str
    severity: str
    time: str
    room: str
    value: float | None
    unit: str
    safe_time_min: float | None
    safe_time_lo_min: float | None
    safe_time_hi_min: float | None
    message: str
    action: str

    def to_dict(self) -> dict:
        """The record as a JSON-ready dict (field order of the contract)."""
        return asdict(self)


# =============== time axis ===============
def time_axis(df: pd.DataFrame) -> tuple[np.ndarray, pd.Series | None]:
    """``(seconds from the first row, timestamps or None)`` of a common-format frame.

    ISO timestamps (strings or parsed) are returned as a datetime Series; numeric timestamps
    (seconds since boot on the firmware log, io.read_common convention) give ``None``.
    """
    ts = df["timestamp"].reset_index(drop=True)
    if pd.api.types.is_numeric_dtype(ts):
        t = ts.to_numpy(dtype=float)
        return t - t[0], None
    stamps = pd.to_datetime(ts)
    return (stamps - stamps.iloc[0]).dt.total_seconds().to_numpy(), stamps


def runs(flag: np.ndarray) -> list[tuple[int, int | None]]:
    """``(first row, first row after)`` of every run of True in ``flag``; None if it lasts to the end."""
    f = np.asarray(flag, dtype=bool)
    edges = np.flatnonzero(np.diff(np.r_[False, f, False].astype(int)))
    return [(int(a), int(b) if b < len(f) else None) for a, b in zip(edges[::2], edges[1::2])]


def _iso(stamps: pd.Series | None, t0: float, t_s: float) -> str:
    """ISO 8601 text of ``t_s`` seconds after the first row (seconds text without dates)."""
    if stamps is None:
        return f"{t0 + t_s:.0f}"
    return (stamps.iloc[0] + pd.Timedelta(seconds=t_s)).strftime("%Y-%m-%dT%H:%M:%S")


def _clock(stamps: pd.Series | None, t0: float, t_s: float) -> str:
    """Wall-clock ``HH:MM`` of ``t_s`` (or ``t = N s`` without dates) for the messages."""
    if stamps is None:
        return f"t = {t0 + t_s:.0f} s"
    return (stamps.iloc[0] + pd.Timedelta(seconds=t_s)).strftime("%H:%M")


def _hm(minutes: float) -> str:
    """``2 h 40 min`` (format of the brief)."""
    h, m = divmod(int(round(minutes)), 60)
    return f"{h} h {m} min"


def _num(x: float | None, nd: int) -> float | None:
    """Rounded float, or None for missing / non-finite values (strict JSON)."""
    if x is None or not np.isfinite(x):
        return None
    return round(float(x), nd)


# =============== safe time ===============
def cut_forecast(df: pd.DataFrame, t_cut_s: float, m_ice: float,
                 cfg: SafeTimeConfig | None = None) -> dict:
    """:func:`coldroom.safetime.forecast` for a cut at ``t_cut_s``, tau learned before the cut.

    tau comes from the OFF cycles of ``df`` before the cut (:func:`safetime.estimate_tau`, past
    cuts not used). Never raises: unusable data give ``status = insufficient_data``, no tau gives
    ``status = no_tau``, with NaN estimates.
    """
    cfg = cfg or SafeTimeConfig()
    try:
        norm = st.load(df, cfg)
    except ValueError:
        return {"status": "insufficient_data", "Mc_min": np.nan}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            tau = st.estimate_tau(norm, cfg, h_stop=t_cut_s, allow_cut=False)
        except ValueError:
            tau = None
    return st.forecast(norm, t_cut_s, m_ice, tau, cfg)


# =============== builder ===============
class _Builder:
    """Shared context of one ``alerts_for`` call (time axis, room, columns)."""

    def __init__(self, df: pd.DataFrame, room: str, cfg: AlertConfig) -> None:
        self.df = df.reset_index(drop=True)
        self.t, self.stamps = time_axis(self.df)
        ts = self.df["timestamp"]
        self.t0 = float(ts.iloc[0]) if self.stamps is None else 0.0
        self.room, self.cfg = room, cfg
        self.T = self.df["T_room"].to_numpy(dtype=float)
        self.out: list[Alert] = []

    def row(self, t_s: float) -> int:
        """Last row at or before ``t_s``."""
        return max(int(np.searchsorted(self.t, t_s, side="right")) - 1, 0)

    def end(self, b: int | None) -> float:
        """Time of row ``b`` (first row after a run), or of the last row when the run is open."""
        return float(self.t[b]) if b is not None else float(self.t[-1])

    def clock(self, t_s: float) -> str:
        """Wall-clock text of ``t_s``."""
        return _clock(self.stamps, self.t0, t_s)

    def add(self, kind: str, t_s: float, value: float | None, unit: str, message: str,
            safe: tuple[float | None, float | None, float | None] = (None, None, None)) -> None:
        """Append one alert of ``kind`` at ``t_s``."""
        time = _iso(self.stamps, self.t0, t_s)
        self.out.append(Alert(
            id=f"{self.room}-{kind}-{time}", type=kind, severity=SEVERITY[kind], time=time,
            room=self.room, value=_num(value, 2), unit=unit, safe_time_min=_num(safe[0], 1),
            safe_time_lo_min=_num(safe[1], 1), safe_time_hi_min=_num(safe[2], 1),
            message=message, action=ACTIONS[kind]))

    # ---------- power cut ----------
    def power_cut(self, a: int, b: int | None, fc: Mapping, max_sim_h: float) -> None:
        """power_cut (+ safe_time_low) for a cut starting at row ``a``; ``b`` = first powered row."""
        t_cut, t_end = float(self.t[a]), self.end(b)
        status = fc.get("status", "ok")
        if status == "power_back":
            return                       # the cut ended inside the window: power_back covers it
        mc = float(fc.get("Mc_min", np.nan))
        clock = self.clock(t_cut)
        if not np.isfinite(mc) and not math.isinf(mc):
            self.add("power_cut", t_cut, self.T[a], "°C", POWER_CUT_NO_ESTIMATE.format(clock=clock))
            return
        window_s = SafeTimeConfig().window_min * 60.0
        t_alert = min(t_cut + window_s, t_end)          # forecast ready at the end of the window
        safe_txt = _hm(mc) if np.isfinite(mc) else f"more than {max_sim_h:.0f} h"   # pending wording
        self.add("power_cut", t_alert, self.T[self.row(t_alert)], "°C",
                 MESSAGES["power_cut"].format(clock=clock, safe=safe_txt),
                 (mc, fc.get("M2_lo_min"), fc.get("M2_hi_min")))
        if not np.isfinite(mc):
            return
        t_low = max(t_alert, t_cut + (mc - self.cfg.safe_time_low_min) * 60.0)
        if t_low < t_end or (b is None and t_low <= t_end):
            left = mc - (t_low - t_cut) / 60.0
            self.add("safe_time_low", t_low, left, "min", MESSAGES["safe_time_low"].format(left=left))

    def power_back(self, a: int, b: int) -> None:
        """power_back at row ``b``, with the highest room temperature of the cut."""
        t_max = float(np.nanmax(self.T[a:b + 1]))
        self.add("power_back", float(self.t[b]), t_max, "°C",
                 MESSAGES["power_back"].format(clock=self.clock(float(self.t[b])), T=t_max))

    # ---------- other sensor alerts ----------
    def door(self) -> None:
        """door_alarm for every opening longer than ``door_alarm_s``."""
        for a, b in runs(self.df["door_open"].to_numpy() > 0.5):
            t_alarm = float(self.t[a]) + self.cfg.door_alarm_s
            if self.end(b) >= t_alarm:
                T = self.T[self.row(t_alarm)]
                self.add("door_alarm", t_alarm, T, "°C",
                         MESSAGES["door_alarm"].format(minutes=self.cfg.door_alarm_s / 60.0, T=T))

    def no_cooling(self) -> None:
        """no_cooling: mains on, compressor off, T_room > set point + margin for ``no_cooling_s``.

        Rows that look like a defrost (T_evap above T_room by ``defrost_evap_above_C``) are not
        counted (ASSUMPTION, AlertConfig).
        """
        d = self.df
        defrost = d["T_evap"].to_numpy(dtype=float) > self.T + self.cfg.defrost_evap_above_C
        flag = ((d["mains_ok"].to_numpy() > 0.5) & (d["compressor_on"].to_numpy() < 0.5)
                & (self.T > ROOM.T_set + self.cfg.no_cooling_margin_C) & ~defrost)
        for a, b in runs(flag):
            t_alarm = float(self.t[a]) + self.cfg.no_cooling_s
            if self.end(b) >= t_alarm:
                self.add("no_cooling", t_alarm, self.T[self.row(t_alarm)], "°C", MESSAGES["no_cooling"])

    # ---------- detection rules ----------
    def maintenance(self, kind: str, t_s: float) -> None:
        """maintenance_* alert at ``t_s``; the fouled message quotes the duty increase if measurable."""
        if kind == "maintenance_refrigerant_leak":
            self.add(kind, t_s, self.T[self.row(t_s)], "°C", MESSAGES[kind])
            return
        pct = self.duty_increase_pct(t_s)
        longer = f"{pct:.0f} % longer" if pct is not None else "longer"
        self.add(kind, t_s, pct, "%" if pct is not None else "", MESSAGES[kind].format(longer=longer))

    def duty_increase_pct(self, t_s: float) -> float | None:
        """Compressor duty over the ``duty_window_h`` before ``t_s`` vs the first window of the file, in %.

        None when the two windows overlap or the reference duty is zero (no measurable increase).
        """
        w = self.cfg.duty_window_h * 3600.0
        if t_s - w < w:
            return None
        s = self.df["compressor_on"].to_numpy(dtype=float)
        ref, now = s[self.t < w].mean(), s[(self.t > t_s - w) & (self.t <= t_s)].mean()
        return None if ref <= 0 else 100.0 * (now / ref - 1.0)


def _cut_start_from_compressor(b: _Builder, t_s: float) -> tuple[int, int | None]:
    """Rows of the compressor-OFF run containing ``t_s`` (power cut seen by a detection rule)."""
    s = b.df["compressor_on"].to_numpy() > 0.5
    for a, e in runs(~s):
        if b.t[a] <= t_s and (e is None or t_s < b.t[e]):
            return a, e
    return b.row(t_s), None


def alerts_for(df: pd.DataFrame, detections: list[tuple[str, float]] | None = None,
               safetime: dict | None = None, room: str = "room-1", *,
               m_ice: float = ALERTS.m_ice_kg, cfg: AlertConfig = ALERTS) -> list[Alert]:
    """Contract alerts for a common-format recording, sorted by time.

    Args:
        df: common CSV columns (docs/interfaces.md 1); ``timestamp`` ISO (string or parsed) or
            seconds since boot.
        detections: ``(rule, t_s)`` from :func:`coldroom.detection.run_pipeline` (``t_s`` = seconds
            from the first row), mapped by :data:`RULE_TO_TYPE`.
        safetime: a forecast dict (keys ``status``, ``Mc_min``, ``M2_lo_min``, ``M2_hi_min``) used
            for every cut instead of computing one; any forecast with these keys may be passed.
        room: room identifier of the records.
        m_ice: kg of ice in the room for the computed forecast.
        cfg: alert thresholds.

    The power_cut alert is timed at the end of the forecast window (``SafeTimeConfig.window_min``
    after the cut, or the last row if earlier): that is when the safe time exists. It is skipped
    when the forecast status is ``power_back`` (power returned within the window); the power_back
    alert then reports the cut. ``safe_time_low`` fires when the remaining safe time
    ``Mc - elapsed`` drops below ``cfg.safe_time_low_min`` while the cut lasts.
    """
    b = _Builder(df, room, cfg)
    st_cfg = SafeTimeConfig()
    has_mains = "mains_ok" in b.df and b.df["mains_ok"].notna().all()
    has_door = "door_open" in b.df and b.df["door_open"].notna().all()
    if has_mains:
        for a, e in runs(b.df["mains_ok"].to_numpy() < 0.5):
            fc = safetime if safetime is not None else cut_forecast(df, float(b.t[a]), m_ice, st_cfg)
            b.power_cut(a, e, fc, st_cfg.max_sim_h)
            if e is not None:
                b.power_back(a, e)
        if {"compressor_on", "T_evap"} <= set(b.df):
            b.no_cooling()
    if has_door:
        b.door()
    for rule, t_s in detections or []:
        kind = RULE_TO_TYPE.get(rule)
        if kind is None or (kind == "door_alarm" and has_door) or (kind == "power_cut" and has_mains):
            continue
        if kind == "power_cut":
            a, e = _cut_start_from_compressor(b, float(t_s))
            fc = safetime if safetime is not None else cut_forecast(df, float(b.t[a]), m_ice, st_cfg)
            b.power_cut(a, e, fc, st_cfg.max_sim_h)
        elif kind == "door_alarm":
            T = b.T[b.row(float(t_s))]
            b.add(kind, float(t_s), T, "°C", MESSAGES[kind].format(minutes=cfg.door_alarm_s / 60.0, T=T))
        else:
            b.maintenance(kind, float(t_s))
    return sorted(b.out, key=lambda x: _seconds(x.time))


# =============== de-duplication ===============
def _seconds(time: str) -> float:
    """Seconds of an alert time (ISO 8601 text, or plain seconds since boot)."""
    try:
        return float(time)
    except ValueError:
        return pd.Timestamp(time).timestamp()


class Deduplicator:
    """De-duplication rule of docs/interfaces.md 2.4, stateful across calls (live use).

    An alert is sent unless the same type was already sent for the same room less than
    ``min_interval_s`` ago AND no different type was raised for that room since.
    """

    def __init__(self, min_interval_s: float = ALERTS.dedup_s) -> None:
        self.min_interval_s = min_interval_s
        self._last_type: dict[str, str] = {}                    # room -> last raised type
        self._last_sent: dict[tuple[str, str], float] = {}      # (room, type) -> last send time

    def filter(self, alerts: Iterable[Alert]) -> list[Alert]:
        """Alerts of ``alerts`` (in order) that should actually be sent."""
        sent = []
        for a in alerts:
            t, key = _seconds(a.time), (a.room, a.type)
            last = self._last_sent.get(key)
            if last is None or self._last_type.get(a.room) != a.type or t - last >= self.min_interval_s:
                sent.append(a)
                self._last_sent[key] = t
            self._last_type[a.room] = a.type
        return sent

