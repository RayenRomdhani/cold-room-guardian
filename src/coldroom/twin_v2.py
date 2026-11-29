"""Improved digital twin (v2) of the cold room, batched along a run axis for Monte-Carlo campaigns.

v2 = the team's v1 twin (:mod:`coldroom.twin`) plus physics that can each be switched off through
:class:`coldroom.config.TwinFeatures`:

* ``two_node``: the lumped capacity C is split into an air node (air and interior surfaces) and a
  product node coupled by ``h_ap``. Walls, door, compressor, defrost heater and PCM act on the
  air; the thermostat and the ``T_room`` probe read the air; ``T_prod_true`` is the food node.
* ``cop_power``: compressor electrical power from a Carnot-fraction COP evaluated at the
  evaporating (``TE_ON``) and condensing (``TC_ON`` + fault offset + ambient offset) temperatures.
  A fixed-displacement compressor's input power is set by its operating point (suction and
  discharge conditions), not by the cooling the system finally delivers, so
  ``P_comp = f_m * Qc_rated / COP(Te_sat, Tc)``. Fouled condenser: Tc rises by ``foul_dtcond``,
  COP falls, power rises while the delivered capacity falls (v1 derating). Refrigerant leak:
  Te_sat falls by ``leak_te_slope_K * loss`` and the mass-flow factor ``f_m = 1 - leak_mflow_k *
  loss`` accounts for the lower suction density; together they give the small power drop
  measured by NIST [18]. Current is ``P_comp / (V_supply * PF)`` and covers the compressor only
  (CT on the compressor line; the defrost heater is excluded from ``current_A`` but included in
  ``P_el_W``).
  Dual reading of the evaporator: the measured ``T_evap`` column keeps v1's probe model (the
  probe warms under a leak because the coil outlet is superheated), while the COP uses the
  saturation temperature ``Te_sat`` (which falls under a leak).
* ``summer_ambient``: ``T_out(t)`` follows a daily cosine from the Tunis-Carthage August normals;
  the condensing temperature follows the ambient with v1's constant approach (TC_ON - T_out).
* ``defrost``: timer defrost; compressor forced off, part of the heater power into the air,
  evaporator probe driven to the termination temperature. A defrost slot that falls in a power
  cut is lost.
* ``quantise``: DS18B20 resolution applied to the measured (noisy) temperatures.
* ``anti_short_cycle``: the compressor cannot restart within ``min_off_s`` of its last stop.

* ``run_variability``: per run, the initial air temperature is uniform in the thermostat band,
  the initial thermostat state is random, and the ambient gets an offset ~ N(0, ambient_sd_K).

With ``TwinFeatures.v1()`` the update equations are exactly those of v1, so ``T_room_true`` is
the same to floating-point precision. State arrays have shape ``(n_runs,)``. Each run has its own
generator from ``numpy.random.SeedSequence(seed).spawn(n_runs)``; it draws the run variability
first and then the sensor noise, so batches with different seeds never share streams.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from coldroom.config import (COMMON_COLUMNS, FAULTS, PCM, ROOM, V2_PARAMS, FaultParams, PCMParams,
                             RoomParams, TwinFeatures, V2Params)
from coldroom.twin import COLUMNS as V1_COLUMNS
from coldroom.twin import event_name, pcm_state, resolve_run, schedule

KELVIN = 273.15
COLUMNS = (COMMON_COLUMNS + tuple(c for c in V1_COLUMNS if c not in COMMON_COLUMNS)
           + ("T_prod_true", "P_el_W"))


def ambient(t_s: np.ndarray, features: TwinFeatures, params: V2Params = V2_PARAMS,
            room: RoomParams = ROOM) -> np.ndarray:
    """Ambient temperature (degC) at simulation times ``t_s`` (s from ``room.START``)."""
    if not features.summer_ambient:
        return np.full(np.shape(t_s), room.T_out, dtype=float)
    hour = (_start_hour(room) + np.asarray(t_s, dtype=float) / 3600.0) % 24.0
    phase = 2 * np.pi * (hour - params.T_out_peak_h) / 24
    return params.T_out_mean + params.T_out_amp * np.cos(phase)


def defrost_mask(t_s: np.ndarray, cut: np.ndarray, features: TwinFeatures,
                 params: V2Params = V2_PARAMS, room: RoomParams = ROOM) -> np.ndarray:
    """True while a timer defrost runs (every 24/n h from ``defrost_first_h``, not in cuts)."""
    if not features.defrost or params.defrost_per_day <= 0:
        return np.zeros(np.shape(t_s), dtype=bool)
    hour = (_start_hour(room) + np.asarray(t_s, dtype=float) / 3600.0) % 24.0
    period_h = 24.0 / params.defrost_per_day
    in_slot = ((hour - params.defrost_first_h) % period_h) < params.defrost_min / 60.0
    return in_slot & ~cut


def cop(t_evap: float | np.ndarray, t_cond: float | np.ndarray,
        params: V2Params = V2_PARAMS) -> float | np.ndarray:
    """Carnot-fraction COP for evaporating / condensing temperatures in degC."""
    return params.eta_carnot * (t_evap + KELVIN) / (t_cond - t_evap)


def _start_hour(room: RoomParams) -> float:
    """Hour of day of the first simulated instant."""
    start = room.START
    return start.hour + start.minute / 60.0 + start.second / 3600.0


def simulate_batch(scenario: str, n_runs: int, pcm_kg: float = 0.0, hours: float | None = None,
                   onset_h: float | None = None, cut_h: float | None = None, seed: int = 1,
                   features: TwinFeatures = TwinFeatures(), noise: bool = True,
                   params: V2Params = V2_PARAMS, room: RoomParams = ROOM,
                   faults: FaultParams = FAULTS, pcm: PCMParams = PCM) -> list[pd.DataFrame]:
    """Simulate ``n_runs`` runs of one scenario; run ``i`` uses ``SeedSequence(seed)`` child ``i``.

    Defaults (duration, onset, cut length) are those of :func:`coldroom.twin.simulate`.
    ``noise=False`` returns noise-free measured columns (still quantised if enabled).
    Each frame has the v1 columns (common CSV columns first) plus ``T_prod_true`` and ``P_el_W``
    (compressor plus defrost heater electrical power).
    """
    if n_runs < 1:
        raise ValueError("n_runs must be >= 1")
    hours, onset_h, cut_h = resolve_run(scenario, pcm_kg, hours, onset_h, cut_h, faults, pcm)
    dt = room.dt
    n_steps = int(hours * 3600 / dt)
    t = np.arange(n_steps) * dt
    active, cut, door = (np.broadcast_to(a, t.shape) for a in
                         schedule(scenario, t, onset_h * 3600, cut_h, faults))
    t_out = ambient(t, features, params, room)
    defrost = defrost_mask(t, cut, features, params, room)

    if features.two_node:
        c_air, c_prod, h_ap = params.C_air, params.C_prod, params.h_ap
    else:
        c_air, c_prod, h_ap = room.C, math.inf, 0.0
    hp, hev = pcm.h_per_kg * pcm_kg, pcm.h_ev_per_kg * pcm_kg

    hi, lo = room.T_set + room.band, room.T_set - room.band
    rngs = [np.random.default_rng(c) for c in np.random.SeedSequence(seed).spawn(n_runs)]
    shape = (n_runs,)
    if features.run_variability:
        init = np.array([[g.uniform(lo, hi), g.random(), g.normal(0.0, params.ambient_sd_K)]
                         for g in rngs])
        t_air, demand, amb_dev = init[:, 0], init[:, 1] < 0.5, init[:, 2]
    else:
        t_air, demand, amb_dev = np.full(shape, room.T_set), np.zeros(shape, dtype=bool), 0.0
    t_prod = np.full(shape, room.T_set)
    s_prev = np.zeros(shape, dtype=bool)
    t_stop = np.full(shape, -np.inf)
    enthalpy = np.full(shape, pcm_kg * pcm.c_ice * pcm.T_pcm0)
    t_ev = np.full(shape, room.T_set)
    t_cd = np.full(shape, room.T_out)
    hours_on = np.zeros(shape)
    zeros = np.zeros(shape)

    out = {name: np.empty((n_steps, n_runs)) for name in
           ("T_air", "T_prod", "T_evap", "T_cond", "s", "T_pcm", "melt", "P_el", "I")}
    for k in range(n_steps):
        t_out_k = t_out[k] + amb_dev                 # per-run ambient (offset 0.0 if disabled)
        # thermostat on the true air temperature; cut / defrost / anti-short-cycle block the start
        demand = np.where(t_air > hi, True, np.where(t_air < lo, False, demand))
        s = demand & (not cut[k]) & (not defrost[k])
        if features.anti_short_cycle:
            s &= s_prev | (t[k] - t_stop >= params.min_off_s)
        t_stop = np.where(s_prev & ~s, t[k], t_stop)
        s_prev = s

        # faults
        qc, cond_off, loss = room.Qc, 0.0, zeros
        if active[k] and scenario == "fouled_condenser":
            qc, cond_off = room.Qc * (1 - faults.foul_loss), faults.foul_dtcond
        if active[k] and scenario == "refrigerant_leak":
            loss = np.minimum(faults.leak_per_h * hours_on, faults.leak_max)
            qc = room.Qc * (1 - loss)
            hours_on = hours_on + s * dt / 3600
        q_door = faults.door_q if door[k] else 0.0
        p_def = params.defrost_W if defrost[k] else 0.0            # heater electrical power
        q_def = p_def * params.defrost_air_frac                    # part of it heating the air

        # PCM node exchanges with the air and is refrozen through the evaporator
        if pcm_kg > 0:
            tp, frac = pcm_state(enthalpy, pcm_kg, pcm)
            q_air_pcm = hp * (t_air - tp)
            q_ev_pcm = np.where(s, np.minimum(hev * np.maximum(tp - room.TE_ON, 0.0), qc), 0.0)
        else:
            tp, frac, q_air_pcm, q_ev_pcm = np.nan, 0.0, 0.0, 0.0

        # air (and product) energy balance, explicit Euler; same expression order as v1
        q_cool = np.where(s, qc - q_ev_pcm, 0.0)
        net = room.UA * (t_out_k - t_air) - q_air_pcm - q_cool + q_door
        if features.defrost:
            net = net + q_def
        if features.two_node:
            q_ap = h_ap * (t_air - t_prod)
            t_air = t_air + (net - q_ap) * dt / c_air
            t_prod = t_prod + q_ap * dt / c_prod
        else:
            t_air = t_air + net * dt / c_air
            t_prod = t_air
        enthalpy = enthalpy + (q_air_pcm - q_ev_pcm) * dt

        # probes: first-order lag towards their targets
        # (measured T_evap: v1 probe model, warmer under a leak because of superheat)
        tc_run = room.TC_ON + cond_off + (t_out_k - room.T_out)   # Tc follows the ambient
        ev_target = np.where(s, room.TE_ON + faults.leak_evap_rise * loss,
                             params.defrost_end_C if defrost[k] else t_air)
        t_ev = t_ev + (ev_target - t_ev) * dt / room.TAU_E
        t_cd = t_cd + (np.where(s, tc_run, t_out_k + 2.0) - t_cd) * dt / room.TAU_C

        # electrical power and compressor current (compressor only: CT on the compressor line,
        # the defrost heater is not in current_A)
        if features.cop_power:
            te_sat = room.TE_ON - params.leak_te_slope_K * loss     # saturation, falls under a leak
            f_m = 1.0 - params.leak_mflow_k * loss                  # lower suction density
            p_comp = f_m * room.Qc / cop(te_sat, tc_run, params)    # set by the operating point
            i_run = p_comp / (params.V_supply * params.PF)
        else:
            i_run = room.I_ON
            p_comp = params.V_supply * params.PF * i_run

        out["T_air"][k], out["T_prod"][k] = t_air, t_prod
        out["T_evap"][k], out["T_cond"][k], out["s"][k] = t_ev, t_cd, s
        out["T_pcm"][k], out["melt"][k] = tp, frac
        out["P_el"][k] = s * p_comp + p_def
        out["I"][k] = i_run

    events = _events(cut, door)
    base = {
        "timestamp": room.START + pd.to_timedelta(t + dt, unit="s"), "t_s": t + dt,
        "door_open": door.astype(int), "fault_active": active.astype(int),
        "scenario": scenario, "mains_ok": (~cut).astype(int), "event": events,
    }
    frames = []
    for i, rng in enumerate(rngs):
        if noise:
            n_t = rng.normal(0.0, room.NOISE_T, (n_steps, 3))
            n_i = rng.normal(0.0, room.NOISE_I, n_steps)
        else:
            n_t, n_i = np.zeros((n_steps, 3)), np.zeros(n_steps)
        meas = [out[c][:, i] + n_t[:, j] for j, c in enumerate(("T_air", "T_evap", "T_cond"))]
        if features.quantise:
            meas = [np.round(m / params.ds18b20_step) * params.ds18b20_step for m in meas]
        s_i = out["s"][:, i].astype(int)
        row = dict(base)
        row.update({
            "T_out": t_out + (amb_dev[i] if features.run_variability else 0.0),
            "T_room": meas[0], "T_evap": meas[1], "T_cond": meas[2], "compressor_on": s_i,
            "current_A": np.where(s_i == 1, out["I"][:, i] + n_i, 0.0),
            "T_pcm": out["T_pcm"][:, i], "melt_frac": out["melt"][:, i],
            "T_room_true": out["T_air"][:, i], "T_prod_true": out["T_prod"][:, i],
            "P_el_W": out["P_el"][:, i],
        })
        frames.append(pd.DataFrame(row, columns=list(COLUMNS)))
    return frames


def _events(cut: np.ndarray, door: np.ndarray) -> np.ndarray:
    """Event label per step, using v1's rule at every change of the cut or door state."""
    events = np.full(len(cut), "", dtype=object)
    prev_cut = np.r_[False, cut[:-1]]
    prev_door = np.r_[False, door[:-1]]
    for k in np.flatnonzero((cut != prev_cut) | (door != prev_door)):
        events[k] = event_name(bool(cut[k]), bool(prev_cut[k]), bool(door[k]), bool(prev_door[k]))
    return events


def simulate(scenario: str = "normal", pcm_kg: float = 0.0, hours: float | None = None,
             onset_h: float | None = None, cut_h: float | None = None, seed: int = 1,
             features: TwinFeatures = TwinFeatures(), noise: bool = True,
             params: V2Params = V2_PARAMS, room: RoomParams = ROOM, faults: FaultParams = FAULTS,
             pcm: PCMParams = PCM) -> pd.DataFrame:
    """Simulate one run: ``simulate_batch(n_runs=1)[0]``."""
    return simulate_batch(scenario, 1, pcm_kg, hours, onset_h, cut_h, seed, features, noise,
                          params, room, faults, pcm)[0]
