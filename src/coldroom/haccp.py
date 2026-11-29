"""Digital HACCP log: one row per calendar day from a common-format recording (Group 4 brief, Step 4).

Definitions (docs/interfaces.md 1 columns):

* door opening = a 0 -> 1 transition of ``door_open``; its minutes are the time until the first
  closed row (or the end of the file);
* power cut = a run of ``mains_ok == 0``; its minutes are the time until the first powered row
  (or the end of the file). Both are counted on the day they start;
* alerts = alerts of ``alerts`` whose ``time`` falls on that day. The log records the alerts
  SENT, so pass the output of :meth:`coldroom.alerts.Deduplicator.filter`, not the raw
  ``alerts_for`` list (which may hold repeats the bot never sent).

Timestamps follow :func:`coldroom.io.read_common`: ISO dates (strings or parsed) give calendar
days; numeric seconds since boot give day ``0, 1, ...`` since boot (pass the same alerts, made
without ``boot_time``).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from coldroom.alerts import Alert, runs, time_axis

COLUMNS = ["day", "T_min", "T_max", "T_mean", "door_openings", "door_open_min", "power_cuts",
           "power_cut_min", "alerts"]


def _days(df: pd.DataFrame) -> tuple[np.ndarray, pd.Series]:
    """``(seconds from the first row, day label of every row)``."""
    t, stamps = time_axis(df)
    if stamps is None:
        raw = df["timestamp"].to_numpy(dtype=float)
        return t, pd.Series(np.floor(raw / 86400.0).astype(int))
    return t, stamps.dt.normalize().dt.date


def _episodes(flag: np.ndarray, t: np.ndarray, day: pd.Series) -> pd.DataFrame:
    """Start day and minutes of every run of ``flag`` (open run: until the last row + one step)."""
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 0.0
    rows = [(day.iloc[a], ((t[b] if b is not None else t[-1] + dt) - t[a]) / 60.0) for a, b in runs(flag)]
    return pd.DataFrame(rows, columns=["day", "minutes"])


def daily_log(df: pd.DataFrame, alerts: list[Alert] | None = None) -> pd.DataFrame:
    """Per day: T_room min/max/mean, door openings (count, minutes), power cuts (count, minutes), alerts.

    ``alerts`` = the alerts sent, i.e. the output of ``Deduplicator.filter``.
    """
    d = df.reset_index(drop=True)
    t, day = _days(d)
    temp = d["T_room"].astype(float).groupby(day.to_numpy())
    log = pd.DataFrame({"T_min": temp.min(), "T_max": temp.max(), "T_mean": temp.mean()})
    for flag, n, mins in ((d["door_open"].to_numpy() > 0.5, "door_openings", "door_open_min"),
                          (d["mains_ok"].to_numpy() < 0.5, "power_cuts", "power_cut_min")):
        ep = _episodes(flag, t, day).groupby("day").minutes
        log[n] = ep.count().reindex(log.index, fill_value=0).astype(int)
        log[mins] = ep.sum().reindex(log.index, fill_value=0.0)
    numeric_days = pd.api.types.is_integer_dtype(day)
    alert_days = [(int(float(a.time) // 86400) if numeric_days else pd.Timestamp(a.time).date())
                  for a in alerts or []]
    counts = pd.Series(alert_days, dtype=object).value_counts()
    log["alerts"] = counts.reindex(log.index, fill_value=0).astype(int)
    return log.rename_axis("day").reset_index()[COLUMNS]
