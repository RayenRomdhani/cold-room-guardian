"""Unified digital twin (v1) of the cold room.

One explicit-Euler loop merges the legacy fault/event simulator (step 2) and the PCM ice node
(step 3). With ``pcm_kg == 0`` all PCM terms vanish and the equations reduce to step 2; with
no fault active they reduce to step 3. Every parameter comes from :mod:`coldroom.config`.

The random number draws follow the legacy order exactly (T_room, T_evap, T_cond noise, then the
current noise only while the compressor runs), so the legacy outputs are reproduced bit for bit.
"""
from __future__ import annotations

import math
import time
from collections.abc import Iterable, Iterator

import numpy as np
import pandas as pd

from coldroom.config import FAULTS, PCM, ROOM, SCENARIOS, FaultParams, PCMParams, RoomParams

COLUMNS = ("timestamp", "t_s", "T_room", "T_evap", "T_cond", "compressor_on", "current_A",
           "door_open", "T_out", "fault_active", "scenario", "mains_ok", "event",
           "T_pcm", "melt_frac", "T_room_true")


def pcm_state(H, m: float, pcm: PCMParams = PCM):
    """Enthalpy method: return (T_pcm, melted fraction) for enthalpy ``H`` of ``m`` kg of ice.

    ``H = 0`` is ice at exactly the melting point (fully frozen). ``H`` may be a float (floats are
    returned) or a numpy array (arrays of the same shape are returned).
    """
    h = np.asarray(H, dtype=float)
    solid, liquid = h < 0, h > m * pcm.Lf
    T = np.where(solid, h / (m * pcm.c_ice),                     # solid, sub-cooled
                 np.where(liquid, (h - m * pcm.Lf) / (m * pcm.c_water),   # liquid, warming up
                          pcm.T_melt))                           # melting plateau
    frac = np.where(solid, 0.0, np.where(liquid, 1.0, h / (m * pcm.Lf)))
    if h.ndim == 0:
        return float(T), float(frac)
    return T, frac


def theory_cycle(room: RoomParams = ROOM) -> dict[str, float]:
    """Analytical ON/OFF times, duty and UA*(T_out-T_set)/Qc of the thermostat cycle."""
    tau = room.C / room.UA
    t_hi, t_lo = room.T_set + room.band, room.T_set - room.band
    t_eq = room.T_out - room.Qc / room.UA
    t_on = tau * math.log((t_hi - t_eq) / (t_lo - t_eq))
    t_off = tau * math.log((room.T_out - t_lo) / (room.T_out - t_hi))
    return {"t_on_s": t_on, "t_off_s": t_off, "duty": t_on / (t_on + t_off),
            "duty_ratio": room.UA * (room.T_out - room.T_set) / room.Qc}


def resolve_run(scenario: str, pcm_kg: float, hours: float | None, onset_h: float | None,
                cut_h: float | None, faults: FaultParams = FAULTS,
                pcm: PCMParams = PCM) -> tuple[float, float, float]:
    """Validate the arguments and fill the defaults; return (hours, onset_h, cut_h)."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario '{scenario}', choose from {SCENARIOS}")
    if pcm_kg < 0:
        raise ValueError("pcm_kg must be >= 0")
    ref = pcm if pcm_kg > 0 else faults
    hours = ref.duration_h if hours is None else hours
    onset_h = ref.onset_h if onset_h is None else onset_h
    cut_h = ref.cut_h if cut_h is None else cut_h
    if scenario != "normal" and onset_h >= hours:
        raise ValueError("onset_h must be smaller than the simulated duration")
    return hours, onset_h, cut_h


def schedule(scenario: str, t, onset: float, cut_h: float, faults: FaultParams = FAULTS):
    """Return (fault active, power cut, door open) at time(s) ``t`` (s); fault onset in s."""
    active = (scenario != "normal") & (t >= onset)
    cut = (scenario == "power_cut") & (onset <= t) & (t < onset + cut_h * 3600)
    door = (scenario == "door_open") & (onset <= t) & (t < onset + faults.door_min * 60)
    return active, cut, door


def event_name(cut: bool, prev_cut: bool, door: bool, prev_door: bool) -> str:
    """Event label of a step: ``power_cut``, ``power_back``, ``door_open`` on their first row."""
    if cut and not prev_cut:
        return "power_cut"
    if prev_cut and not cut:
        return "power_back"
    if door and not prev_door:
        return "door_open"
    return ""


def _steps(scenario: str, pcm_kg: float, hours: float | None, onset_h: float | None,
           cut_h: float | None, seed: int, room: RoomParams, faults: FaultParams,
           pcm: PCMParams) -> Iterator[dict]:
    """Run the simulation and yield one row dict per time step."""
    hours, onset_h, cut_h = resolve_run(scenario, pcm_kg, hours, onset_h, cut_h, faults, pcm)
    dt = room.dt
    rng = np.random.default_rng(seed)
    onset = onset_h * 3600
    hp, hev = pcm.h_per_kg * pcm_kg, pcm.h_ev_per_kg * pcm_kg        # W/K
    T, on = room.T_set, False
    H = pcm_kg * pcm.c_ice * pcm.T_pcm0                               # initial enthalpy
    Te, Tc, hours_on = room.T_set, room.T_out, 0.0
    prev_cut = prev_door = False
    for k in range(int(hours * 3600 / dt)):
        t = k * dt
        active, cut, door = schedule(scenario, t, onset, cut_h, faults)

        # thermostat (hysteresis on the true temperature); a power cut forces s = 0
        if T > room.T_set + room.band:
            on = True
        elif T < room.T_set - room.band:
            on = False
        s = 0 if cut else int(on)

        # faults
        qc, cond_off, loss = room.Qc, 0.0, 0.0
        if active and scenario == "fouled_condenser":
            qc, cond_off = room.Qc * (1 - faults.foul_loss), faults.foul_dtcond
        if active and scenario == "refrigerant_leak":
            loss = min(faults.leak_per_h * hours_on, faults.leak_max)
            qc = room.Qc * (1 - loss)
            hours_on += s * dt / 3600
        q_door = faults.door_q if door else 0.0

        # PCM node: heat from the room, refreezing through the evaporator
        if pcm_kg > 0:
            Tp, frac = pcm_state(H, pcm_kg, pcm)
            q_room_pcm = hp * (T - Tp)
            q_ev_pcm = min(hev * max(Tp - room.TE_ON, 0.0), qc) if s else 0.0
        else:
            Tp, frac, q_room_pcm, q_ev_pcm = np.nan, 0.0, 0.0, 0.0

        # room energy balance (explicit Euler); refreezing capacity is not available to the room
        q_cool_room = (qc - q_ev_pcm) if s else 0.0
        T += (room.UA * (room.T_out - T) - q_room_pcm - q_cool_room + q_door) * dt / room.C
        H += (q_room_pcm - q_ev_pcm) * dt

        # evaporator and condenser probes: first-order lag towards their target
        Te += ((room.TE_ON + faults.leak_evap_rise * loss if s else T) - Te) * dt / room.TAU_E
        Tc += ((room.TC_ON + cond_off if s else room.T_out + 2.0) - Tc) * dt / room.TAU_C

        event = event_name(cut, prev_cut, door, prev_door)
        prev_cut, prev_door = cut, door

        yield {
            "timestamp": room.START + pd.to_timedelta(t + dt, unit="s"), "t_s": t + dt,
            "T_room": T + rng.normal(0, room.NOISE_T),
            "T_evap": Te + rng.normal(0, room.NOISE_T),
            "T_cond": Tc + rng.normal(0, room.NOISE_T),
            "compressor_on": s,
            "current_A": room.I_ON + rng.normal(0, room.NOISE_I) if s else 0.0,
            "door_open": int(door), "T_out": room.T_out, "fault_active": int(active),
            "scenario": scenario, "mains_ok": 0 if cut else 1, "event": event,
            "T_pcm": Tp, "melt_frac": frac, "T_room_true": T,
        }


def simulate(scenario: str = "normal", pcm_kg: float = 0.0, hours: float | None = None,
             onset_h: float | None = None, cut_h: float | None = None, seed: int = 1,
             room: RoomParams = ROOM, faults: FaultParams = FAULTS,
             pcm: PCMParams = PCM) -> pd.DataFrame:
    """Simulate one scenario and return all signals plus the ground truth (``T_room_true``).

    Defaults: 48 h, onset 12 h, 3 h cut without PCM; 24 h, onset 12 h, 4 h cut with PCM.
    ``event`` marks ``power_cut``, ``power_back`` and ``door_open`` on their first row.
    """
    rows = list(_steps(scenario, pcm_kg, hours, onset_h, cut_h, seed, room, faults, pcm))
    return pd.DataFrame(rows, columns=list(COLUMNS))


def pace(rows: Iterable[dict], speed: float = 60.0, dt: float = ROOM.dt) -> Iterator[dict]:
    """Yield ``rows`` one by one, sleeping ``dt / speed`` s after each (no sleep if speed <= 0).

    Speed 60 = 1 simulated minute per second. Also used for the v2 twin's rows
    (``scripts/twin_publisher.py``).
    """
    delay = dt / speed if speed > 0 else 0.0
    for row in rows:
        yield row
        if delay:
            time.sleep(delay)


def stream(scenario: str, pcm_kg: float = 0.0, speed: float = 60.0,
           seed: int = 1) -> Iterator[dict]:
    """Yield the rows of :func:`simulate` one by one, sleeping ``dt / speed`` s per step."""
    yield from pace(_steps(scenario, pcm_kg, None, None, None, seed, ROOM, FAULTS, PCM), speed)
