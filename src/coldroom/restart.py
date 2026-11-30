"""Restart of several rooms when the power comes back: simultaneous vs staggered compressor starts.

Every room is a v2 twin run (:func:`coldroom.twin_v2.simulate`, scenario ``power_cut``, no
sensor noise): normal operation, then a ``RestartParams.cut_h`` cut, then recovery; room ``i``
uses seed ``seed + i`` (its own initial state and ambient offset). The twin's physics is reused
as is, including its anti-short-cycle minimum OFF time.

* Simultaneous: the mains return at the same instant for all rooms; every thermostat calls for
  cooling, so every compressor starts on the same step.
* Staggered: a restart delay holds room ``i`` off for ``i x delay_s`` more, which for the room
  is exactly a cut longer by that delay; the twin is run with that cut length.

* Staggered defrost (variant): as staggered, and room ``i``'s timer defrost also starts
  ``i x defrost_offset_min`` later (``V2Params.defrost_first_h``), so that the end of the
  defrosts no longer restarts all compressors together.

Total current = sum of the twin's compressor currents (running current from its COP model; it
follows the ambient and is returned as ``I_run_A`` by :func:`restart_summary`) plus, for
``inrush_s`` after every compressor start, the locked-rotor current
``inrush_factor x`` running current (research.md 4, Danfoss [23],[24]). The current is
piecewise constant between the twin steps and the inrush edges, so it is sampled exactly at
those break points.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from coldroom import twin_v2
from coldroom.config import FAULTS, RESTART, ROOM, V2_PARAMS, RestartParams

#: Restart strategies of :func:`restart_study` (simultaneous, staggered, staggered + per-room defrost offsets).
STRATEGIES = ("simultaneous", "staggered", "staggered_defrost")


def _rooms(n_rooms: int, staggered: bool, delay_s: float, seed: int, p: RestartParams,
           defrost_offset_min: float = 0.0) -> list[pd.DataFrame]:
    """Twin run of every room (same length; staggered rooms get a cut longer by ``i x delay_s``,
    and a defrost clock shifted by ``i x defrost_offset_min``)."""
    hours = FAULTS.onset_h + p.cut_h + p.post_h
    return [twin_v2.simulate("power_cut", hours=hours, onset_h=FAULTS.onset_h,
                             cut_h=p.cut_h + (i * delay_s / 3600.0 if staggered else 0.0),
                             seed=seed + i, noise=False,
                             params=replace(V2_PARAMS, defrost_first_h=V2_PARAMS.defrost_first_h
                                            + i * defrost_offset_min / 60.0))
            for i in range(n_rooms)]


def _study(n_rooms: int, staggered: bool, delay_s: float, inrush_factor: float, inrush_s: float,
           seed: int, p: RestartParams, defrost_offset_min: float = 0.0) -> tuple[pd.DataFrame, dict]:
    """(total current after power back, statistics) of one restart."""
    if n_rooms < 1 or delay_s < 0 or inrush_s < 0:
        raise ValueError("n_rooms must be >= 1, delay_s and inrush_s >= 0")
    rooms = _rooms(n_rooms, staggered, delay_s, seed, p, defrost_offset_min)
    t = rooms[0].t_s.to_numpy()
    t_back = float(t[np.flatnonzero(np.diff(rooms[0].mains_ok.to_numpy()) == 1)[0] + 1])
    on = [r.compressor_on.to_numpy() for r in rooms]
    cur = [r.current_A.to_numpy() for r in rooms]
    starts = [t[np.flatnonzero((np.diff(s) == 1) & (t[1:] >= t_back)) + 1] for s in on]

    grid = np.unique(np.concatenate([t[t >= t_back]] + [s + inrush_s for s in starts]))
    idx = np.searchsorted(t, grid, side="right") - 1
    total, running = np.zeros(len(grid)), np.zeros(len(grid), dtype=int)
    for s, c, st in zip(on, cur, starts):
        i_room = c[idx].copy()
        for s0 in st:
            i_room[(grid >= s0) & (grid < s0 + inrush_s)] *= inrush_factor
        total += i_room
        running += s[idx]
    frame = pd.DataFrame({"t_s": grid - t_back, "I_total_A": total, "n_running": running})
    frame.attrs["first_start_s"] = tuple(float(st[0] - t_back) for st in starts)

    hi = ROOM.T_set + ROOM.band
    rec = [t[np.flatnonzero((t >= t_back) & (r.T_room_true.to_numpy() <= hi))] for r in rooms]
    onset = FAULTS.onset_h * 3600.0
    row_total = np.sum(cur, axis=0)
    pre = row_total[(t >= onset - p.pre_window_h * 3600.0) & (t < onset)].mean()
    post = row_total[(t >= t_back) & (t < t_back + p.demand_window_h * 3600.0)].mean()
    recovery_s = max((x[0] - t_back) if len(x) else np.inf for x in rec)
    stats = dict(
        peak_A=float(total[frame.t_s.to_numpy() <= recovery_s].max()),
        peak_A_later=float(total[frame.t_s.to_numpy() > recovery_s].max(initial=0.0)),
        max_T_room=float(max(r.T_room_true.max() for r in rooms)),
        recovery_h=float(recovery_s / 3600.0),
        I_run_A=float(np.mean([c[np.searchsorted(t, st[0])] for c, st in zip(cur, starts)])),
        restore_demand_ratio=float(post / pre),
    )
    return frame, stats


def simulate_restart(n_rooms: int = RESTART.n_rooms, staggered: bool = True,
                     delay_s: float = RESTART.delay_s, inrush_factor: float = RESTART.inrush_factor,
                     inrush_s: float = RESTART.inrush_s, seed: int = RESTART.seed,
                     p: RestartParams = RESTART) -> pd.DataFrame:
    """Total compressor current vs time after the power comes back.

    Columns ``t_s`` (s after power back), ``I_total_A`` (A, valid from ``t_s`` to the next row)
    and ``n_running`` (compressors on). ``attrs["first_start_s"]``: first start of each room.
    """
    return _study(n_rooms, staggered, delay_s, inrush_factor, inrush_s, seed, p)[0]


def restart_summary(n_rooms: int = RESTART.n_rooms, delay_s: float = RESTART.delay_s,
                    inrush_factor: float = RESTART.inrush_factor, inrush_s: float = RESTART.inrush_s,
                    seed: int = RESTART.seed, p: RestartParams = RESTART) -> dict:
    """Peak current simultaneous vs staggered, and the temperature cost of staggering.

    The peaks are those of the restart phase, from power back until ``recovery_h``.
    ``peak_A_later_*`` is the highest current in the rest of the ``post_h`` window: with the
    twin's timer defrost on the same clock in every room, the compressors restart together at
    the end of each defrost, whatever the restart strategy. The ``_staggered_defrost`` keys
    repeat the staggered restart with per-room defrost offsets (``p.defrost_offset_min``).

    ``max_T_room`` (degC, true air) and ``recovery_h`` (h from power back until every room is
    back at or below the top of the 2-4 degC band) are those of the staggered restart (the
    worse case); the ``_simultaneous`` keys give the other. ``restore_demand_ratio`` = mean
    current in the first ``demand_window_h`` after power back / mean before the cut, to compare
    with the 1.41-3.43 cold-load pick-up range of [25] (``p.restore_ratio_range``).
    """
    return restart_study(n_rooms, delay_s, inrush_factor, inrush_s, seed, p)[0]


def restart_study(n_rooms: int = RESTART.n_rooms, delay_s: float = RESTART.delay_s,
                  inrush_factor: float = RESTART.inrush_factor, inrush_s: float = RESTART.inrush_s,
                  seed: int = RESTART.seed, p: RestartParams = RESTART) -> tuple[dict, dict[str, pd.DataFrame]]:
    """``(restart_summary, traces)``: the summary and the total-current frame of each strategy
    (:data:`STRATEGIES`, columns as :func:`simulate_restart`), from the same three runs."""
    (f_sim, sim), (f_stag, stag), (f_sdef, sdef) = (
        _study(n_rooms, False, delay_s, inrush_factor, inrush_s, seed, p),
        _study(n_rooms, True, delay_s, inrush_factor, inrush_s, seed, p),
        _study(n_rooms, True, delay_s, inrush_factor, inrush_s, seed, p, p.defrost_offset_min))
    traces = dict(zip(STRATEGIES, (f_sim, f_stag, f_sdef)))
    return dict(
        peak_A_staggered_defrost=sdef["peak_A"], peak_A_later_staggered_defrost=sdef["peak_A_later"],
        recovery_h_staggered_defrost=sdef["recovery_h"],
        peak_A_simultaneous=sim["peak_A"], peak_A_staggered=stag["peak_A"],
        peak_reduction_pct=100.0 * (1.0 - stag["peak_A"] / sim["peak_A"]),
        max_T_room=stag["max_T_room"], recovery_h=stag["recovery_h"],
        max_T_room_simultaneous=sim["max_T_room"], recovery_h_simultaneous=sim["recovery_h"],
        peak_A_later_simultaneous=sim["peak_A_later"], peak_A_later_staggered=stag["peak_A_later"],
        I_run_A=sim["I_run_A"], restore_demand_ratio=sim["restore_demand_ratio"],
        n_rooms=n_rooms, delay_s=delay_s, inrush_factor=inrush_factor, inrush_s=inrush_s,
    ), traces
