"""Reading and writing the common CSV format, and the merged loader of the legacy scripts.

``normalise`` is the shared body of the two legacy ``load_csv`` functions (detection and
safe-time): time parsing, state parsing, sort / de-duplicate, rebasing of ``t`` to 0, debounce
and logging-gap segments. It behaves exactly like both of them; the only difference between the
two consumers is the alias dictionary (``DETECTION_ROLES`` or ``SAFETIME_ROLES``), which is
kept separate on purpose: the detection ``T_amb`` aliases exclude ``T_out``, so ambient
compensation is not switched on for twin files.
"""
from __future__ import annotations

import logging
import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from coldroom.config import COMMON_COLUMNS

log = logging.getLogger(__name__)

#: Role -> accepted column names (case-insensitive) of the legacy detection loader.
DETECTION_ROLES: dict[str, list[str]] = {
    "T_room":        ["T_room", "T", "T_air", "T_int", "temp_room", "temperature", "T_chamber"],
    "T_cond":        ["T_cond", "T_condenser", "Tcond"],
    "T_evap":        ["T_evap", "T_evaporator", "Tevap"],
    "T_amb":         ["T_amb", "T_ambient", "Tamb", "T_ext", "T_outdoor", "ambient"],
    "compressor_on": ["compressor_on", "s", "comp_on", "compressor", "compressor_state", "state", "on"],
    "current_A":     ["current_A", "current", "I", "I_A", "I_comp", "compressor_current"],
    "door":          ["door_open", "door", "door_contact", "door_state"],
    "fault":         ["fault", "fault_active", "label", "anomaly", "is_fault"],
    # Not in the legacy detection loader: mains state, used only by ``mains_gates_cut_rule``.
    "power_ok":      ["power_ok", "mains_ok", "grid_ok", "power_available", "power_on"],
}

#: Role -> accepted column names of the legacy safe-time loader.
SAFETIME_ROLES: dict[str, list[str]] = {
    "T_room":        ["T_room", "T", "T_air", "T_int", "temp_room", "temperature", "T_chamber"],
    "T_out":         ["T_out", "T_amb", "T_ambient", "T_ext", "T_outside"],
    "compressor_on": ["compressor_on", "s", "comp_on", "compressor", "compressor_state", "state", "on"],
    "current_A":     ["current_A", "current", "I", "I_A", "I_comp", "compressor_current"],
    "power_ok":      ["power_ok", "mains_ok", "grid_ok", "power_available", "power_on"],
}

#: Time column names and their factor to seconds (None = timestamp: numeric seconds or a date).
TIME_ALIASES: list[tuple[str, int | None]] = [
    ("t_s", 1), ("time_s", 1), ("seconds", 1), ("t_min", 60), ("time_min", 60),
    ("t_h", 3600), ("time_h", 3600), ("time", 1), ("t", 1), ("timestamp", None), ("datetime", None)]

_NUMERIC_ROLES = ("T_room", "T_cond", "T_evap", "T_amb", "T_out")
_FALSE_FAULT_TEXT = ["0", "0.0", "", "nan", "normal", "none", "false", "ok"]


def find_column(df: pd.DataFrame, names: Sequence[str], exclude: set[str] | frozenset[str] = frozenset()) -> str | None:
    """First column of ``df`` matching one of ``names`` (case-insensitive, stripped), or None."""
    low = {c.strip().lower(): c for c in df.columns if c not in exclude}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    return None


def to_time(raw: pd.DataFrame) -> tuple[pd.Series, str]:
    """Time in seconds and the name of the column it came from.

    A column is numeric if more than 90 % of its cells are; otherwise it is parsed as dates and
    counted from its first valid value. A column already parsed as datetime is handled as dates.
    """
    for name, factor in TIME_ALIASES:
        col = find_column(raw, [name])
        if col is None:
            continue
        if not pd.api.types.is_datetime64_any_dtype(raw[col]):
            num = pd.to_numeric(raw[col], errors="coerce")
            if num.notna().mean() > 0.9:                 # numeric time (a few NaN rows are allowed)
                return num * (factor or 1), col
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            dt = pd.to_datetime(raw[col], errors="coerce")
        if dt.notna().mean() > 0.9:
            return (dt - dt.dropna().iloc[0]).dt.total_seconds(), col
    raise ValueError(f"no time column (looked for {[n for n, _ in TIME_ALIASES]})")


def parse_state(series: pd.Series) -> pd.Series:
    """0/1 from true/false, on/off, yes/no or numbers (NaN where unreadable)."""
    txt = series.astype(str).str.strip().str.lower()
    m = txt.map({"true": 1, "false": 0, "on": 1, "off": 0, "yes": 1, "no": 0})
    return m.fillna(pd.to_numeric(series, errors="coerce"))


def debounce(s: np.ndarray, t: np.ndarray, min_s: float) -> np.ndarray:
    """Merge interior ON/OFF runs shorter than ``min_s`` into the previous state (removes glitches)."""
    s = s.astype(int).copy()
    for _ in range(5):
        edges = np.r_[0, np.flatnonzero(np.diff(s)) + 1, len(s)]
        changed = False
        for i in range(1, len(edges) - 2):
            a, b = edges[i], edges[i + 1]
            if t[b] - t[a] < min_s:
                s[a:b] = s[a - 1]
                changed = True
        if not changed:
            break
    return s


def normalise(raw: pd.DataFrame, roles: Mapping[str, Sequence[str]], *, min_rows: int, min_run_s: float,
              gap_factor: float, t_out_default: float | None = None) -> pd.DataFrame:
    """Turn any raw CSV frame into the analysis frame (merged legacy ``load_csv``).

    Args:
        raw: frame as read from a CSV (strings or numbers; a datetime time column is accepted).
        roles: role -> accepted column names; ``DETECTION_ROLES`` or ``SAFETIME_ROLES``. Roles not in
            the mapping are not read (their columns come out as NaN, ``fault`` as False).
        min_rows: minimum number of usable rows (10 for detection, 20 for safe-time).
        min_run_s: debounce length in seconds; 0 = automatic, ``max(60, 3 * dt)``.
        gap_factor: a step larger than ``gap_factor * dt`` starts a new segment ``seg``.
        t_out_default: constant used for ``T_out`` when the data has none (safe-time uses
            ``SafeTimeConfig.t_out``). With None the column stays NaN. A ``T_out`` that exists is
            interpolated over its gaps.

    Returns:
        Columns ``t, T_room, T_cond, T_evap, T_amb, T_out, current_A, compressor_on, door, fault,
        power_ok, seg`` (the union of what both consumers need; consumers select theirs).
        ``attrs["dt"]`` is the median sampling step, ``attrs["has_tout"]`` tells whether a
        ``T_out`` column was read.

    Raises:
        ValueError: no time column, no room temperature, no compressor state or current, or too few rows.
    """
    t, tcol = to_time(raw)
    used = {tcol}
    nan = pd.Series(np.nan, index=raw.index)

    def pick(role: str) -> str | None:
        col = find_column(raw, roles[role], used) if role in roles else None
        if col is not None:
            used.add(col)
        return col

    def num(role: str) -> pd.Series:
        col = pick(role)
        return pd.to_numeric(raw[col], errors="coerce") if col else nan

    if find_column(raw, roles["T_room"], used) is None:
        raise ValueError(f"no room temperature column (looked for {list(roles['T_room'])})")
    d = pd.DataFrame({"t": t.to_numpy(float), **{r: num(r) for r in _NUMERIC_ROLES}})
    ccol = pick("compressor_on")
    icol = pick("current_A")
    cur = pd.to_numeric(raw[icol], errors="coerce") if icol else nan
    d["current_A"] = cur
    if ccol is not None:
        d["compressor_on"] = (parse_state(raw[ccol]).ffill().fillna(0) > 0.5).astype(int)
    elif icol is not None:
        d["compressor_on"] = (cur.fillna(0) > 0.5 * np.nanpercentile(cur, 95)).astype(int)
        warnings.warn("compressor state derived from the current (> 50 % of the 95th percentile)")
    else:
        raise ValueError("need a compressor state column or a current column")
    dcol = pick("door")
    d["door"] = (parse_state(raw[dcol]).fillna(0) > 0.5).astype(float) if dcol else np.nan
    fcol = pick("fault")
    if fcol is not None:
        f = raw[fcol].astype(str).str.lower().str.strip()
        d["fault"] = ~f.isin(_FALSE_FAULT_TEXT)
    else:
        d["fault"] = False
    pcol = pick("power_ok")
    d["power_ok"] = pd.to_numeric(raw[pcol], errors="coerce") if pcol else np.nan

    d = d[d.t.notna() & d.T_room.notna()].sort_values("t").drop_duplicates("t").reset_index(drop=True)
    if len(d) < min_rows:
        raise ValueError(f"fewer than {min_rows} usable rows")
    d["t"] = d.t - d.t.iloc[0]
    dt = float(np.median(np.diff(d.t)))
    d["compressor_on"] = debounce(d.compressor_on.to_numpy(), d.t.to_numpy(), min_run_s or max(60.0, 3 * dt))
    d["seg"] = np.r_[0, np.cumsum(np.diff(d.t) > gap_factor * dt)]       # split at logging gaps
    if d.seg.iloc[-1] > 0:
        log.info("%d logging gap(s); cycles never span a gap", d.seg.iloc[-1])
    d.attrs["has_tout"] = bool(d.T_out.notna().any())
    if d.attrs["has_tout"]:
        d["T_out"] = d.T_out.interpolate(limit_direction="both")
    elif t_out_default is not None:
        d["T_out"] = t_out_default
    d.attrs["dt"] = dt
    return d[["t", "T_room", "T_cond", "T_evap", "T_amb", "T_out", "current_A", "compressor_on",
              "door", "fault", "power_ok", "seg"]]


def read_common(path: str | Path) -> pd.DataFrame:
    """Read a common-format CSV, keeping every column.

    ``timestamp`` is parsed when it holds ISO dates and left numeric when it holds seconds since
    boot (firmware serial log). Empty ``event`` cells become ``""``.
    """
    df = pd.read_csv(path)
    if "timestamp" in df.columns and not pd.api.types.is_numeric_dtype(df["timestamp"]):
        df["timestamp"] = pd.to_datetime(df["timestamp"])
    if "event" in df.columns:
        df["event"] = df["event"].fillna("").astype(str)
    return df


def write_common(df: pd.DataFrame, path: str | Path, float_format: str = "%.3f") -> None:
    """Write ``df`` as a common-format CSV: common columns first, then the extras.

    Dates are written as ``YYYY-MM-DDTHH:MM:SS``; empty ``event`` cells stay empty. Lines end
    with LF on every platform.
    """
    out = df.copy()
    if "timestamp" in out.columns and pd.api.types.is_datetime64_any_dtype(out["timestamp"]):
        out["timestamp"] = out["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%S")
    if "event" in out.columns:
        out["event"] = out["event"].fillna("")
    first = [c for c in COMMON_COLUMNS if c in out.columns]
    out = out[first + [c for c in out.columns if c not in first]]
    out.to_csv(path, index=False, float_format=float_format, lineterminator="\n")
