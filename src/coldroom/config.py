"""All model, detection, safe-time and impact parameters of the project (single source of truth).

Values marked ``ASSUMPTION`` are not measured or cited; they must be labelled as such wherever
they are printed. Values with a ``source`` comment come from the team's legacy scripts or from
the literature file ``research.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


@dataclass(frozen=True)
class RoomParams:
    """Lumped cold-room model (step 1/2 of the legacy scripts) and sensor constants."""

    C: float = 400e3          # J/K, thermal capacity of the room
    UA: float = 15.0          # W/K, wall conductance
    Qc: float = 700.0         # W, cooling power of the compressor
    T_out: float = 25.0       # degC, ambient
    T_set: float = 3.0        # degC, thermostat set point
    band: float = 1.0         # degC, hysteresis half-band
    dt: float = 10.0          # s, simulation step
    TE_ON: float = -8.0       # degC, evaporator probe while the compressor runs
    TC_ON: float = 37.0       # degC, condenser probe while the compressor runs
    I_ON: float = 1.2         # A, compressor current while running
    TAU_E: float = 60.0       # s, lag of the evaporator probe
    TAU_C: float = 180.0      # s, lag of the condenser probe
    NOISE_T: float = 0.05     # degC, temperature sensor noise (std)
    NOISE_I: float = 0.03     # A, current sensor noise (std)
    START: pd.Timestamp = pd.Timestamp("2026-11-26 00:00:00")   # first timestamp of every run


@dataclass(frozen=True)
class FaultParams:
    """Fault and event parameters (step 2 of the legacy scripts)."""

    foul_loss: float = 0.15       # fouled condenser: fraction of Qc lost
    foul_dtcond: float = 9.0      # degC, fouled condenser: rise of T_cond
    leak_per_h: float = 0.01      # refrigerant leak: fraction of Qc lost per hour of run time
    leak_max: float = 0.9         # refrigerant leak: cap on the lost fraction
    leak_evap_rise: float = 20.0  # refrigerant leak: T_evap rises by this x lost fraction (degC)
    door_q: float = 400.0         # W, heat load while the door is open
    door_min: float = 30          # min, door-open duration
    cut_h: float = 3.0            # h, power-cut duration
    onset_h: float = 12.0         # h, fault onset
    duration_h: float = 48.0      # h, simulated duration


@dataclass(frozen=True)
class PCMParams:
    """Phase-change material (ice) parameters (step 3 of the legacy scripts)."""

    T_melt: float = 0.0           # degC, melting point
    Lf: float = 334e3             # J/kg, latent heat of fusion
    c_ice: float = 2100.0         # J/kg/K
    c_water: float = 4186.0       # J/kg/K
    T_pcm0: float = -3.0          # degC, initial ice temperature
    h_per_kg: float = 10.0        # W/K per kg of ice, room <-> PCM exchange (ASSUMPTION)
    h_ev_per_kg: float = 40.0 / 3  # W/K per kg of ice, PCM <-> evaporator refreezing (ASSUMPTION)
    cut_h: float = 4.0            # h, power-cut duration
    onset_h: float = 12.0         # h, cut start
    duration_h: float = 24.0      # h, simulated duration
    cases: dict[str, float] = field(
        default_factory=lambda: {"no_pcm": 0.0, "pcm_3kg": 3.0, "pcm_6kg": 6.0})   # case -> kg of ice


@dataclass(frozen=True)
class Limits:
    """Product temperature limits."""

    T_low: float = 4.0   # degC, secondary limit (dairy)
    T_high: float = 8.0  # degC, headline safe-time limit


@dataclass(frozen=True)
class DetectionConfig:
    """Thresholds of the fault-detection rules (legacy detection ``Config``, verbatim)."""

    window_h: float = 6.0          # averaging window of the drift rules
    min_cycles: int = 3            # minimum cycles in a window
    duty_rel: float = 0.15         # fouled condenser: duty > normal * (1 + duty_rel)
    tcond_fault_C: float = 5.0     # fouled condenser: T_cond above normal by more than this
    tcond_ok_C: float = 2.0        # leak: T_cond within this of normal
    k_leak: float = 3.0            # leak: sigmas for duty up / pull-down down
    k_event: float = 4.0           # door / power cut: sigmas on ON / OFF duration
    door_pull_ratio: float = 0.6   # door: pull-down below this fraction of normal
    door_on_ratio: float = 1.8     # door: ON run also longer than this multiple of the normal ON time
    door_min_s: float = 300.0      # door contact open longer than this (direct sensor)
    cut_margin_C: float = 0.5      # direct power cut: T_room above normal maximum + margin
    min_run_s: float = 0.0         # debounce; 0 = auto: max(60 s, 3 * sampling step)
    gap_factor: float = 5.0        # a step larger than gap_factor * dt is a logging gap
    if_streak: int = 3             # Isolation Forest: consecutive anomalous cycles
    if_quantile: float = 0.005     # Isolation Forest: score quantile used as threshold
    cooldown_h: float = 6.0        # events closer than this belong to the same alarm episode
    drop_first_cycle: bool = True  # drop the start-up cycle of each normal file


@dataclass(frozen=True)
class SafeTimeConfig:
    """Safe-time estimation settings (legacy safetime ``Config``; PCM conductance and limit updated).

    C, t_out, lf, t_melt and c_water are kept verbatim from legacy step 5 for regression parity
    (c_water is 4.18e3 there, 4186 in PCMParams).
    """

    t_lim: float = Limits.T_high           # degC, safety limit (headline 8 degC)
    t_out: float = 25.0                    # degC, used when the CSV has no T_out column
    C: float = 400e3                       # J/K, thermal capacity of the room (from calibration)
    ua_pcm_kg: float = PCMParams.h_per_kg  # W/K per kg of ice, ASSUMED value used by M2
    ua_pcm_unc: float = 0.2                # +-20 % uncertainty band on UA_pcm for M2
    t_melt: float = 0.0                    # degC
    lf: float = 334e3                      # J/kg latent heat of fusion
    c_water: float = 4.18e3                # J/kg/K
    window_min: float = 10.0               # minutes of the cut used by M1 and M3
    tau_skip_s: float = 120.0              # ignore the first seconds of each OFF phase / cut
    tau_min_len_s: float = 600.0           # shortest OFF phase used for tau
    tau_min_phases: int = 3
    tau_source: str = "auto"               # auto | cycles | cut
    min_run_s: float = 0.0                 # debounce, 0 = auto: max(60 s, 3 dt)
    gap_factor: float = 5.0
    sim_dt: float = 5.0                    # s, step of the forward model
    max_sim_h: float = 16.0                # forward model gives up after this long (estimate = inf)


@dataclass(frozen=True)
class ImpactAssumptions:
    """Inputs of the energy / cost / CO2 impact estimate (Tunisia)."""

    unit_power_kW: float = 3.0          # ASSUMPTION: electrical power of one cold-room unit (Phase 1 poster)
    duty: float = 0.60                  # ASSUMPTION: compressor duty cycle (Phase 1 poster)
    saving_fraction: float = 0.10       # ASSUMPTION: energy saved by early fault detection (Phase 1 poster)
    # source: research.md 5a, refs [26],[27] (STEG BT non-residential, in force since 01/05/2022): 391 millimes/kWh
    # for the tranche above 500 kWh/month (a 3 kW x 0.60 unit uses about 1300 kWh/month), excl. 19 % VAT
    # and the 5 + 5 millimes/kWh surtaxes.
    tariff_TND_per_kWh: float = 0.391
    # source: research.md 5a, refs [26],[27]: 333 millimes/kWh, tranche 301-500 kWh/month, same exclusions.
    # Sensitivity lower bound only, not the applicable tariff.
    tariff_low_TND_per_kWh: float = 0.333
    # source: IEA Emissions Factors 2023 via EPIC Deploy 2026, research.md 5b, ref [30];
    # alternative: IFI 2019 combined margin for efficiency projects, 0.404 kg/kWh, ref [29].
    co2_kg_per_kWh: float = 0.468
    device_cost_TND: float = 150.0      # ASSUMPTION: prototype cost, upper end of the 100-150 TND brief range
    hours_per_year: float = 8760.0      # source: 365 x 24 h


ROOM = RoomParams()
FAULTS = FaultParams()
PCM = PCMParams()
LIMITS = Limits()

SCENARIOS = ("normal", "fouled_condenser", "refrigerant_leak", "door_open", "power_cut")

#: Column order of the common CSV format (docs/interfaces.md); extra columns follow.
COMMON_COLUMNS = ("timestamp", "T_room", "T_evap", "T_cond", "door_open", "current_A",
                  "compressor_on", "mains_ok", "event")

#: One colour per scenario and PCM case, same in every figure (Okabe-Ito, colour-blind safe).
COLORS = {
    "normal": "#0072B2",
    "fouled_condenser": "#E69F00",
    "refrigerant_leak": "#CC79A7",
    "door_open": "#009E73",
    "power_cut": "#D55E00",
    "no_pcm": "#999999",
    "pcm_3kg": "#56B4E9",
    "pcm_6kg": "#000000",
}
