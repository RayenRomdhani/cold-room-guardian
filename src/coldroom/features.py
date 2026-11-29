"""Cycle features of a normalised cold-room recording (ported from legacy step 4)."""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

#: Columns of the per-cycle table.
CYCLE_COLS = ["start_s", "off_start_s", "end_s", "t_on_min", "t_off_min", "duty", "pulldown_C_min",
              "T_cond_on", "T_evap_on", "T_amb_on"]


def slope_down(t: np.ndarray, T: np.ndarray, a: int, b: int) -> float:
    """Cooling rate (degC/min, positive = cooling) from a straight-line fit over samples a..b-1.

    Returns nan when fewer than 3 samples are available.
    """
    if b - a < 3:
        return np.nan
    return -np.polyfit((t[a:b] - t[a]) / 60.0, T[a:b], 1)[0]


def cycle_features(df: pd.DataFrame) -> pd.DataFrame:
    """One row per complete cycle: an ON run followed by a finished OFF run, inside one segment."""
    rows = []
    for _, g in df.groupby("seg"):
        t, T, s = g.t.to_numpy(), g.T_room.to_numpy(), g.compressor_on.to_numpy()
        Tc, Te, Ta = g.T_cond.to_numpy(), g.T_evap.to_numpy(), g.T_amb.to_numpy()
        edges = np.r_[0, np.flatnonzero(np.diff(s)) + 1, len(s)]
        for i in range(len(edges) - 2):
            a, b, c = edges[i], edges[i + 1], edges[i + 2]
            if s[a] != 1 or a == 0 or c == len(s):       # skip truncated first run / unfinished OFF run
                continue
            t_on, t_off = t[b] - t[a], t[c] - t[b]
            if t_on <= 0 or t_off <= 0:
                continue
            rows.append(dict(
                start_s=t[a], off_start_s=t[b], end_s=t[c],
                t_on_min=t_on / 60, t_off_min=t_off / 60, duty=t_on / (t_on + t_off),
                pulldown_C_min=slope_down(t, T, a, b),
                T_cond_on=pd.Series(Tc[a:b]).mean(), T_evap_on=pd.Series(Te[a:b]).mean(),
                T_amb_on=pd.Series(Ta[a:c]).mean()))
    return pd.DataFrame(rows, columns=CYCLE_COLS)


def derive(c: pd.DataFrame, use_amb: bool, slope: float, amb_mean: float) -> pd.DataFrame:
    """Add T_cond_eff (T_cond - T_amb if ambient is used) and duty_c (duty corrected for ambient)."""
    c = c.copy()
    if use_amb:
        if len(c) and c.T_amb_on.isna().all():
            warnings.warn("normal data has an ambient column but this file does not: results unreliable")
        c["T_cond_eff"] = c.T_cond_on - c.T_amb_on
        c["duty_c"] = c.duty - slope * (c.T_amb_on - amb_mean)
    else:
        c["T_cond_eff"] = c.T_cond_on
        c["duty_c"] = c.duty
    return c
