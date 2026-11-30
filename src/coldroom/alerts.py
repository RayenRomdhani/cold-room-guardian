"""Contract alerts (docs/interfaces.md 2.4) from a recording, detection events and a safe-time forecast.

Sources of alerts:

* the sensors of the common CSV: ``mains_ok`` runs give ``power_cut`` / ``safe_time_low`` /
  ``power_back``, the door contact gives ``door_alarm``, mains on + compressor off + warm room
  gives ``no_cooling`` (definitions of docs/interfaces.md 2.3);
* the detection rules of :mod:`coldroom.detection` (``run_pipeline`` events ``(rule, t_s)``),
  mapped to the contract vocabulary by :data:`RULE_TO_TYPE`. A rule whose situation is already
  read from a sensor column (door contact, mains) is not mapped again, so the sensor alert (with
  its safe time) is the only one;
* a safe-time forecaster called once per cut: by default the air forecast of
  :func:`coldroom.safetime.forecast` (:func:`air_forecaster`); :func:`with_product` adds a
  product (food) forecast, whose 8 degC time then becomes the alert's safe time.

Every alert is a pure function of the data up to its own ``time``, so replaying ``alerts_for``
on a growing frame gives the same records (same ids) again; :class:`Deduplicator` drops ids it
has already seen.

Message wording: the Group 4 brief (Dashboard and Telegram Alerts, Step 2, written in English),
with the key value filled in. Texts the brief has no wording for are listed in
:data:`PENDING_WORDING` ("team wording pending").
"""
from __future__ import annotations

import math
import warnings
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from coldroom import safetime as st
from coldroom.config import ALERTS, ROOM, AlertConfig, SafeTimeConfig

#: ``forecaster(frame up to the end of the forecast window, t_cut_s) -> forecast dict``.
#: Keys read: ``status``; air ``Mc_min``, ``M2_lo_min``, ``M2_hi_min``; product
#: ``prod_8C_min``, ``prod_8C_lo_min``, ``prod_8C_hi_min`` (and ``prod_status`` when the dict
#: holds both). ``t_cut_s`` is in seconds from the first row of the frame.
Forecaster = Callable[[pd.DataFrame, float], Mapping]

#: Product-forecast keys carried into the alert (coldroom.product output).
PRODUCT_KEYS = ("prod_8C_min", "prod_8C_lo_min", "prod_8C_hi_min")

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

#: Safe-time text of the power_cut message: the brief's "2 h 40 min" plus the clock time it
#: runs to (team wording pending for the "(safe until ...)" part), or "more than N h".
SAFE_UNTIL = "{hm} (safe until {until})"
SAFE_BEYOND = "more than {hours:.0f} h"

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
                   "SAFE_UNTIL '(safe until ...)'", "SAFE_BEYOND", "ACTIONS['power_back']",
                   "ACTIONS['maintenance_refrigerant_leak']")


@dataclass(frozen=True)
class Alert:
    """One alert record of the contract (docs/schemas/alert.json).

    ``safe_time_*`` count minutes from ``cut_start`` (the start of the cut), not from ``time``.
    ``safe_time_min`` is the food (product) safe time when a product forecast is available, else
    the air safe time; ``air_safe_time_min`` is always the air one. Both extra fields are null
    for alerts that are not about a cut.
    """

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
    air_safe_time_min: float | None = None
    cut_start: str | None = None

    def to_dict(self) -> dict:
        """The record as a JSON-ready dict (contract fields first, then the extra fields)."""
        return asdict(self)


# =============== time axis ===============
def time_axis(df: pd.DataFrame, boot_time: pd.Timestamp | str | None = None
              ) -> tuple[np.ndarray, pd.Series | None]:
    """``(seconds from the first row, timestamps or None)`` of a common-format frame.

    ISO timestamps (strings or parsed) are returned as a datetime Series. Numeric timestamps
    (seconds since boot on the firmware log, io.read_common convention) give ``None``, unless
    ``boot_time`` (wall-clock time of boot) is given: then timestamps = boot_time + seconds.
    """
    ts = df["timestamp"].reset_index(drop=True)
    if pd.api.types.is_numeric_dtype(ts):
        if boot_time is None:
            t = ts.to_numpy(dtype=float)
            return t - t[0], None
        stamps = pd.Timestamp(boot_time) + pd.to_timedelta(ts.astype(float), unit="s")
    else:
        stamps = pd.to_datetime(ts)
    return (stamps - stamps.iloc[0]).dt.total_seconds().to_numpy(), stamps


def runs(flag: np.ndarray) -> list[tuple[int, int | None]]:
    """``(first row, first row after)`` of every run of True in ``flag``; None if it lasts to the end."""
    f = np.asarray(flag, dtype=bool)
    edges = np.flatnonzero(np.diff(np.r_[False, f, False].astype(int)))
    return [(int(a), int(b) if b < len(f) else None) for a, b in zip(edges[::2], edges[1::2])]


def _hm(minutes: float) -> str:
    """``2 h 40 min`` (format of the brief)."""
    h, m = divmod(int(round(minutes)), 60)
    return f"{h} h {m} min"


def _num(x: float | None, nd: int) -> float | None:
    """Rounded float, or None for missing / non-finite values (strict JSON)."""
    if x is None or not np.isfinite(x):
        return None
    return round(float(x), nd)


# =============== forecasters ===============
def cut_forecast(df: pd.DataFrame, t_cut_s: float, m_ice: float,
                 cfg: SafeTimeConfig | None = None, tau_info: Mapping | None = None) -> dict:
    """:func:`coldroom.safetime.forecast` (air) for a cut at ``t_cut_s``.

    tau: ``tau_info`` when given (e.g. a commissioning tau learned once on a no-PCM history).
    Otherwise, only for a room without ice (``m_ice == 0``), tau is learned from the OFF cycles of
    ``df`` before the cut (:func:`safetime.estimate_tau`, past cuts not used). With ice and no
    ``tau_info`` there is no tau (``status = no_tau``): :func:`safetime.estimate_tau` assumes a
    room without PCM, so learning it on a room with ice would count the ice twice.
    Never raises: unusable data give ``status = insufficient_data``, no tau gives
    ``status = no_tau``, with NaN estimates.
    """
    cfg = cfg or SafeTimeConfig()
    try:
        norm = st.load(df, cfg)
    except ValueError:
        return {"status": "insufficient_data", "Mc_min": np.nan}
    tau = tau_info
    if tau is None and m_ice == 0:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                tau = st.estimate_tau(norm, cfg, h_stop=t_cut_s, allow_cut=False)
            except ValueError:
                tau = None
    return st.forecast(norm, t_cut_s, m_ice, tau, cfg)


def air_forecaster(m_ice: float = ALERTS.m_ice_kg, cfg: SafeTimeConfig | None = None,
                   tau_info: Mapping | None = None) -> Forecaster:
    """Default forecaster: the air safe time of :func:`cut_forecast` (``tau_info`` injected if given)."""
    return lambda df, t_cut_s: cut_forecast(df, t_cut_s, m_ice, cfg, tau_info)


def with_product(product: Forecaster, air: Forecaster | None = None) -> Forecaster:
    """Forecaster giving the air forecast plus the product keys of ``product`` (food safe time).

    ``product(df, t_cut_s)`` returns the product-forecast dict (``prod_8C_min``,
    ``prod_8C_lo_min``, ``prod_8C_hi_min``, ``status``); its status is kept as ``prod_status``.
    """
    air = air or air_forecaster()

    def both(df: pd.DataFrame, t_cut_s: float) -> dict:
        out, prod = dict(air(df, t_cut_s)), product(df, t_cut_s)
        out.update({k: prod.get(k, np.nan) for k in PRODUCT_KEYS})
        out["prod_status"] = prod.get("status", "ok")
        return out
    return both


def safe_times(fc: Mapping) -> tuple[float, float, float, float]:
    """``(safe, lo, hi, air)`` minutes from a forecast dict (NaN when missing).

    ``safe, lo, hi`` are the product 8 degC times when the product forecast is ok and not NaN,
    else the air ``Mc_min, M2_lo_min, M2_hi_min``; ``air`` is always ``Mc_min``.
    """
    def get(key: str) -> float:
        v = fc.get(key)
        return float("nan") if v is None else float(v)
    air = get("Mc_min")
    prod_ok = fc.get("prod_status", fc.get("status", "ok")) == "ok"
    if prod_ok and not math.isnan(get("prod_8C_min")):
        return get("prod_8C_min"), get("prod_8C_lo_min"), get("prod_8C_hi_min"), air
    return air, get("M2_lo_min"), get("M2_hi_min"), air


# =============== builder ===============
class _Builder:
    """Shared context of one ``alerts_for`` call (time axis, room, columns)."""

    def __init__(self, df: pd.DataFrame, room: str, cfg: AlertConfig,
                 boot_time: pd.Timestamp | str | None) -> None:
        self.df = df.reset_index(drop=True)
        self.t, self.stamps = time_axis(self.df, boot_time)
        self.t0 = float(self.df["timestamp"].iloc[0]) if self.stamps is None else 0.0
        self.room, self.cfg = room, cfg
        self.T = self.df["T_room"].to_numpy(dtype=float)
        self.out: list[Alert] = []

    def row(self, t_s: float) -> int:
        """Last row at or before ``t_s``."""
        return max(int(np.searchsorted(self.t, t_s, side="right")) - 1, 0)

    def end(self, b: int | None) -> float:
        """Time of row ``b`` (first row after a run), or of the last row when the run is open."""
        return float(self.t[b]) if b is not None else float(self.t[-1])

    def iso(self, t_s: float) -> str:
        """ISO 8601 text of ``t_s`` (plain seconds since boot without dates)."""
        if self.stamps is None:
            return f"{self.t0 + t_s:.0f}"
        return (self.stamps.iloc[0] + pd.Timedelta(seconds=t_s)).strftime("%Y-%m-%dT%H:%M:%S")

    def clock(self, t_s: float) -> str:
        """Wall-clock ``HH:MM`` of ``t_s`` (``t = N s`` without dates) for the messages."""
        if self.stamps is None:
            return f"t = {self.t0 + t_s:.0f} s"
        return (self.stamps.iloc[0] + pd.Timedelta(seconds=t_s)).strftime("%H:%M")

    def add(self, kind: str, t_s: float, value: float | None, unit: str, message: str,
            safe: tuple[float, float, float, float] | None = None, cut_s: float | None = None) -> None:
        """Append one alert of ``kind`` at ``t_s``; ``safe`` = (safe, lo, hi, air) minutes."""
        time = self.iso(t_s)
        s = safe or (None, None, None, None)
        self.out.append(Alert(
            id=f"{self.room}-{kind}-{time}", type=kind, severity=SEVERITY[kind], time=time,
            room=self.room, value=_num(value, 2), unit=unit, safe_time_min=_num(s[0], 1),
            safe_time_lo_min=_num(s[1], 1), safe_time_hi_min=_num(s[2], 1),
            message=message, action=ACTIONS[kind], air_safe_time_min=_num(s[3], 1),
            cut_start=None if cut_s is None else self.iso(cut_s)))

    # ---------- power cut ----------
    def power_cut(self, a: int, b: int | None, forecaster: Forecaster, st_cfg: SafeTimeConfig) -> None:
        """power_cut (+ safe_time_low) for a cut starting at row ``a``; ``b`` = first powered row.

        Emitted once, at the end of the forecast window ``t_cut + window_min``, from the data up
        to that instant only (stable id when replayed). Nothing is emitted while the window is
        incomplete, nor when the power returns inside it (the power_back alert reports the cut).
        """
        t_cut = float(self.t[a])
        t_ready = t_cut + st_cfg.window_min * 60.0
        if (b is not None and self.t[b] <= t_ready) or self.t[-1] < t_ready:
            return
        fc = forecaster(self.df[self.t <= t_ready], t_cut)
        if fc.get("status") == "power_back":
            return
        safe = safe_times(fc)
        est, clock, value = safe[0], self.clock(t_cut), self.T[self.row(t_ready)]
        if math.isnan(est):
            self.add("power_cut", t_ready, value, "°C", POWER_CUT_NO_ESTIMATE.format(clock=clock),
                     safe, t_cut)
            return
        text = (SAFE_UNTIL.format(hm=_hm(est), until=self.clock(t_cut + est * 60.0))
                if math.isfinite(est) else SAFE_BEYOND.format(hours=st_cfg.max_sim_h))
        self.add("power_cut", t_ready, value, "°C", MESSAGES["power_cut"].format(clock=clock, safe=text),
                 safe, t_cut)
        if not math.isfinite(est):
            return
        t_low = max(t_ready, t_cut + (est - self.cfg.safe_time_low_min) * 60.0)
        if (b is None and t_low <= self.t[-1]) or (b is not None and t_low < self.t[b]):
            left = est - (t_low - t_cut) / 60.0
            self.add("safe_time_low", t_low, left, "min", MESSAGES["safe_time_low"].format(left=left),
                     safe, t_cut)

    def power_back(self, a: int, b: int) -> None:
        """power_back at row ``b``, with the highest room temperature of the cut."""
        t_max = float(np.nanmax(self.T[a:b + 1]))
        self.add("power_back", float(self.t[b]), t_max, "°C",
                 MESSAGES["power_back"].format(clock=self.clock(float(self.t[b])), T=t_max),
                 cut_s=float(self.t[a]))

    # ---------- other sensor alerts ----------
    def door(self) -> None:
        """door_alarm for every opening longer than ``door_alarm_s``."""
        for a, b in runs(self.df["door_open"].to_numpy() > 0.5):
            t_alarm = float(self.t[a]) + self.cfg.door_alarm_s
            if self.end(b) >= t_alarm:
                T = self.T[self.row(t_alarm)]
                self.add("door_alarm", t_alarm, T, "°C",
                         MESSAGES["door_alarm"].format(minutes=self.cfg.door_alarm_s / 60.0, T=T))

    def defrost(self) -> np.ndarray:
        """Rows excused as a defrost: T_evap above T_room, at most ``defrost_max_min`` per run."""
        like = self.df["T_evap"].to_numpy(dtype=float) > self.T + self.cfg.defrost_evap_above_C
        out = np.zeros(len(like), dtype=bool)
        for a, b in runs(like):
            idx = np.arange(a, len(like) if b is None else b)
            out[idx[self.t[idx] - self.t[a] < self.cfg.defrost_max_min * 60.0]] = True
        return out

    def no_cooling(self) -> None:
        """no_cooling: mains on, compressor off, T_room > set point + margin for ``no_cooling_s``.

        Defrost rows (:meth:`defrost`, ASSUMPTION in AlertConfig) are not counted; a defrost
        longer than ``defrost_max_min`` (stuck heater) is counted after that time.
        """
        d = self.df
        flag = ((d["mains_ok"].to_numpy() > 0.5) & (d["compressor_on"].to_numpy() < 0.5)
                & (self.T > ROOM.T_set + self.cfg.no_cooling_margin_C) & ~self.defrost())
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
               forecaster: Forecaster | None = None, room: str = "room-1", *,
               m_ice: float = ALERTS.m_ice_kg, cfg: AlertConfig = ALERTS,
               boot_time: pd.Timestamp | str | None = None) -> list[Alert]:
    """Contract alerts for a common-format recording, sorted by time.

    Args:
        df: common CSV columns (docs/interfaces.md 1); ``timestamp`` ISO (string or parsed) or
            seconds since boot.
        detections: ``(rule, t_s)`` from :func:`coldroom.detection.run_pipeline` (``t_s`` = seconds
            from the first row), mapped by :data:`RULE_TO_TYPE`.
        forecaster: called once per cut (see :data:`Forecaster`); default
            :func:`air_forecaster` with ``m_ice``. Use :func:`with_product` for the food safe time.
        room: room identifier of the records.
        m_ice: kg of ice in the room for the default forecaster.
        cfg: alert thresholds.
        boot_time: wall-clock time of boot for firmware frames with seconds-since-boot
            timestamps; without it, ``time`` and ``id`` hold seconds since boot.

    ``power_cut`` is emitted once, ``window_min`` after the cut (when the forecast exists),
    from the data up to that instant; nothing before (the firmware ``guardian/events`` power_cut
    gives the immediate notice), and nothing if the power returns first (``power_back`` reports
    the cut). ``safe_time_low`` fires when the remaining safe time ``safe_time_min - elapsed``
    drops below ``cfg.safe_time_low_min`` while the cut lasts.
    """
    b = _Builder(df, room, cfg, boot_time)
    st_cfg = SafeTimeConfig()
    forecaster = forecaster or air_forecaster(m_ice, st_cfg)
    has_mains = "mains_ok" in b.df and b.df["mains_ok"].notna().all()
    has_door = "door_open" in b.df and b.df["door_open"].notna().all()
    if has_mains:
        for a, e in runs(b.df["mains_ok"].to_numpy() < 0.5):
            b.power_cut(a, e, forecaster, st_cfg)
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
            b.power_cut(*_cut_start_from_compressor(b, float(t_s)), forecaster, st_cfg)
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

    An ``id`` already processed is dropped (replaying ``alerts_for`` on a growing frame returns
    the earlier alerts again). A new alert is then sent unless the same type was already sent
    for the same room less than ``min_interval_s`` ago AND no different type was raised for that
    room since.
    """

    def __init__(self, min_interval_s: float = ALERTS.dedup_s) -> None:
        self.min_interval_s = min_interval_s
        self._seen_ids: set[str] = set()
        self._last_type: dict[str, str] = {}                    # room -> last raised type
        self._last_sent: dict[tuple[str, str], float] = {}      # (room, type) -> last send time

    def filter(self, alerts: Iterable[Alert]) -> list[Alert]:
        """Alerts of ``alerts`` (in order) that should actually be sent."""
        sent = []
        for a in alerts:
            if a.id in self._seen_ids:
                continue
            self._seen_ids.add(a.id)
            t, key = _seconds(a.time), (a.room, a.type)
            last = self._last_sent.get(key)
            if last is None or self._last_type.get(a.room) != a.type or t - last >= self.min_interval_s:
                sent.append(a)
                self._last_sent[key] = t
            self._last_type[a.room] = a.type
        return sent
