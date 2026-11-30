"""All model, detection, safe-time and impact parameters of the project (single source of truth).

Values marked ``ASSUMPTION`` are not measured or cited; they must be labelled as such wherever
they are printed. Values with a ``source`` comment come from the team's legacy scripts or from
the literature file ``research.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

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
    # The settings below are hard-coded in legacy step 4 (not tunable there either).
    min_profile_cycles: int = 5    # legacy step 4: fewest normal cycles to learn a profile
    min_slope_cycles: int = 30     # legacy step 4: fewest clean cycles to fit the ambient duty slope
    amb_std_min_C: float = 0.5     # legacy step 4: ambient spread needed for the duty slope
    troom_percentile: float = 99.9  # legacy step 4: percentile of normal T_room for the direct cut rule
    cur_off_frac: float = 0.2      # legacy step 4: "no current" = this fraction of the median ON current
    if_n_estimators: int = 300     # legacy step 4: Isolation Forest trees
    if_seed: int = 0               # legacy step 4: Isolation Forest random_state
    min_ref_cycles: int = 100      # legacy step 4: held-out cycles needed to set the forest threshold
    warn_cycles: int = 30          # legacy step 4: warn below this many normal cycles
    duty_rel_candidates: tuple[float, ...] = (0.10, 0.15, 0.20, 0.25, 0.30)   # legacy step 4
    floor_rel: dict[str, float] = field(default_factory=lambda: {
        "t_on_min": 0.02, "t_off_min": 0.02, "pulldown_C_min": 0.02})   # legacy step 4: sigma >= 2 % of median
    floor_abs: dict[str, float] = field(default_factory=lambda: {
        "duty_c": 0.01, "T_cond_eff": 0.5, "T_evap_on": 0.5})           # legacy step 4: absolute sigma floor
    sweep: dict[str, tuple[str, tuple[float, ...]]] = field(default_factory=lambda: {
        "fouled_condenser": ("duty_rel", (0.10, 0.15, 0.20, 0.25)),
        "refrigerant_leak": ("k_leak", (2.0, 3.0, 4.0)),
        "door_open": ("k_event", (3.0, 4.0, 5.0)),
        "power_cut": ("k_event", (3.0, 4.0, 5.0))})                      # legacy step 4: sensitivity sweep
    # Not in legacy step 4 (False keeps its behaviour). When a door contact is logged, the door
    # flag inferred from a cycle (long ON, weak pull-down) counts only if the contact was open
    # during that cycle: otherwise it neither raises door_open nor masks the cycle from the
    # drift rules (a leak or fouling also gives long, weak cycles).
    door_contact_gates_cycle_rule: bool = False
    # Not in legacy step 4 (False keeps its behaviour). When the mains state is logged, the
    # cycle (long OFF) power-cut flag counts only if mains_ok == 0 during that OFF phase, and the
    # direct "no current and warm air" cut rule only on rows with mains_ok == 0 (a timer defrost
    # also stops the compressor, gives long OFF phases and warms the air).
    mains_gates_cut_rule: bool = False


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
    # Half-width of the M2 band in standard errors of tau (legacy step 5 uses tau +- 2 se;
    # about 95 % coverage only if the tau error is normal, which is an ASSUMPTION).
    tau_band_k: float = 2.0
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
    t_out_pre_s: float = 600.0             # s, pre-cut part of the T_out median window (legacy step 5)
    hp_max_factor: float = 6.0             # M3 hp search up to this x ua_pcm_kg x m_ice (legacy step 5)
    hp_max_floor: float = 20.0             # W/K, lower bound of the M3 hp search range (legacy step 5)
    hp_grid_n: int = 241                   # M3 coarse grid points (legacy step 5)
    hp_fine_n: int = 81                    # M3 fine grid points around the coarse best (legacy step 5)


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


@dataclass(frozen=True)
class TwinFeatures:
    """Physics switches of the v2 twin (each one can be turned off for the ablation table)."""

    two_node: bool = True          # air node + product node instead of one lumped room
    cop_power: bool = True         # electrical power from a Carnot-fraction COP
    summer_ambient: bool = True    # daily sinusoidal Tunis summer ambient instead of 25 degC
    defrost: bool = True           # timer defrost with heater, compressor forced off
    quantise: bool = True          # DS18B20 0.0625 degC steps on measured temperatures
    anti_short_cycle: bool = True  # minimum OFF time before the compressor may restart
    run_variability: bool = True   # per-run random initial state and ambient offset (Monte Carlo)

    @classmethod
    def v1(cls) -> "TwinFeatures":
        """All switches off: the v2 equations reduce to the team's v1 twin."""
        return cls(False, False, False, False, False, False, False)


@dataclass(frozen=True)
class V2Params:
    """Parameters of the v2 twin physics (only used when the matching TwinFeatures flag is on)."""

    # ASSUMPTION: no published air/product split for a walk-in room was found (research.md 1b gap).
    # Room volume from the envelope implied by UA: A = UA/U = 15/0.227 = 66 m2 (research.md 1a,
    # refs [1],[3], computed), taken as a cube: V = (66/6)^1.5 = 36.5 m3. Air at 3 degC:
    # 36.5 m3 x 1.278 kg/m3 x 1006 J/kg/K = 47 kJ/K. Interior surfaces in fast contact with the air
    # (h_i A = 9.3 x 66 = 614 W/K, time constant ~3 min): 0.5 mm steel inner panel skins,
    # 66 m2 x 0.5 mm x 7850 kg/m3 x 460 J/kg/K = 119 kJ/K (standard steel properties; 0.5 mm skin
    # is an ASSUMPTION within the usual 0.4-0.6 mm). Sum 166 kJ/K. Not validated against a
    # measured walk-in warming curve (none found, research.md 1b).
    C_air: float = 166e3      # J/K
    # ASSUMPTION: remainder of the team's calibrated C = 400 kJ/K (about 67 kg of food at
    # 3.5 kJ/kg/K, a light load).
    C_prod: float = 400e3 - 166e3   # J/K
    # ASSUMPTION: inside surface coefficient h_i = 9.3 W/m2/K (source: research.md 1a, ref [1],
    # citing ASHRAE 2021) times an exposed product/crate area of 3 m2 (ASSUMPTION: ~7 crates of
    # 10 kg). Product time constant C_prod/h_ap = 2.3 h ("a few hours").
    h_ap: float = 9.3 * 3.0   # W/K
    # source: research.md 4, Danfoss datasheets [23],[24] at Te = -10 degC, Tc = 45 degC
    # (Carnot COP 263.15/55 = 4.78): COP 795/540 = 1.47 -> 0.308 [23]; 945/555 = 1.70 -> 0.356 [24];
    # mean 0.33 (computed).
    eta_carnot: float = 0.33
    # source: research.md [42], IEC 60038 nominal low-voltage supply 230 V; Danfoss datasheets
    # [23],[24] rated 220-240 V 50 Hz.
    V_supply: float = 230.0   # V
    # source: research.md 4, refs [23],[24] (computed, assuming the running current is quoted at
    # 230 V): PF = P_in / (V I) = 540/(230 x 3.37) = 0.70 [23]; 555/(230 x 2.76) = 0.87 [24];
    # mean 0.79.
    PF: float = 0.79
    # source: research.md [40], WMO Climatological Standard Normals 1991-2020, station
    # TUNIS_CARTHAGE (WMO 60715), NCEI accession 0253808, file TunisCarthage_60715.csv: August (warmest month) mean daily
    # max 34.5 degC, mean daily min 22.9 degC, daily mean 28.7 degC. T_out_mean = (34.5 + 22.9)/2.
    # ASSUMPTION: the room and its condenser sit in an unconditioned back room / kitchen yard, so
    # the ambient equals the outdoor shade temperature (no building damping, no kitchen heat gains).
    T_out_mean: float = 28.7  # degC
    # source: same WMO normals [40], amplitude = (34.5 - 22.9)/2 = 5.8 K.
    T_out_amp: float = 5.8    # K
    # ASSUMPTION: daily maximum in mid-afternoon (15:00 local); the normals give no hour.
    T_out_peak_h: float = 15.0  # h
    # ASSUMPTION: trade-press guidance (not peer reviewed, not in research.md) gives 2-6 timer
    # defrosts per day, 4 for high ambient humidity; 4/day chosen for a Tunisian summer.
    defrost_per_day: int = 4
    # ASSUMPTION: 20 min per defrost; trade press quotes 30-45 min mainly for freezers, a +3 degC
    # chiller coil clears faster.
    defrost_min: float = 20.0  # min
    # ASSUMPTION: 400 W electric heater (electrical power) for a ~0.7 kW evaporator.
    defrost_W: float = 400.0   # W
    # ASSUMPTION: half of the heater energy reaches the air node during defrost; the rest melts the
    # frost (drained as water; the latent load that formed it is not modelled either) or stays in
    # the coil metal. Evaporator fans are normally stopped during defrost.
    defrost_air_frac: float = 0.5
    # ASSUMPTION: first defrost at 02:00, then every 24/defrost_per_day h (02, 08, 14, 20 h).
    defrost_first_h: float = 2.0  # h
    # ASSUMPTION: evaporator probe target during defrost = typical termination thermostat setting.
    defrost_end_C: float = 10.0   # degC
    # source: research.md [41], DS18B20 datasheet, 12-bit resolution = 0.0625 degC.
    ds18b20_step: float = 0.0625  # degC
    # ASSUMPTION: 3 min anti-short-cycle (minimum OFF) delay, the usual default of commercial
    # refrigeration controllers; protects the compressor from restarting against high head pressure.
    min_off_s: float = 180.0      # s
    # source: research.md 3, NIST [18] Table D.6 (computed): undercharge 10/20/30 % gives capacity
    # -5.9/-12.2/-19.0 % and evaporating saturation temperature -0.75/-3.2/-5.7 K. Least-squares
    # slope through the origin vs the capacity-loss fraction: 27.9 K per unit loss. Used only for
    # the COP (Te_sat); the measured T_evap column keeps v1's rising probe reading (superheat).
    # Linear extrapolation beyond 19 % loss is an ASSUMPTION.
    leak_te_slope_K: float = 27.9
    # source: research.md 3, NIST [18] Table D.6: compressor + fan power -1.0/-1.7/-2.8 % at the same
    # capacity losses. Mass-flow factor (1 - k * loss), k fitted by least squares (computed) so that
    # (1 - k L) * COP(TE_ON) / COP(TE_ON - slope L) reproduces those values at TE_ON = -8 degC,
    # TC_ON = 37 degC: model -0.6/-1.5/-3.1 %. Represents the lower suction density (mass flow).
    leak_mflow_k: float = 0.79
    # ASSUMPTION: day-to-day ambient variation between Monte-Carlo runs, N(0, 0.5 K) offset on
    # T_out; smaller than the 5.8 K daily amplitude.
    ambient_sd_K: float = 0.5     # K


@dataclass(frozen=True)
class ProductProbeConfig:
    """Virtual product probe and two-node product forecast (ASSUMPTION).

    The probe is a first-order lag of the measured air with ``tau_p = C_prod / h_ap``, physically
    a food-simulant probe (e.g. a DS18B20 in a glycol bottle). The forecast integrates an air node
    (``C_air``, ``UA = C_air / tau``, tau from past OFF cycles) coupled to a product node
    (``C_prod``, ``h_ap``). The defaults are the v2 twin's air/product split (V2Params, itself an
    ASSUMPTION). ``two_node=False`` is a lumped room: the product is the room air (no lag) and
    ``C_air`` is the whole room capacity.
    """

    two_node: bool = True
    C_air: float = V2Params.C_air    # J/K
    C_prod: float = V2Params.C_prod  # J/K
    h_ap: float = V2Params.h_ap      # W/K

    @property
    def tau_p_s(self) -> float:
        """Product time constant in seconds (0 for a lumped room)."""
        return self.C_prod / self.h_ap if self.two_node else 0.0


#: Probe for a lumped room (v1 twin, two_node off): the product IS the room air, full C.
LUMPED_PROBE = ProductProbeConfig(two_node=False, C_air=RoomParams.C)


@dataclass(frozen=True)
class EvaluationConfig:
    """Sizes, seeds and calibration settings of the evaluation on the twin (choices, not physics).

    Seed blocks (:meth:`seed_blocks`) never overlap; this is checked at construction. v1 uses
    ``seed + i`` for run ``i``; v2 uses the children of ``numpy.random.SeedSequence(seed)``.
    """

    n_normal: int = 8              # normal runs the profile is learned from
    normal_seed: int = 100
    normal_h: float = 24.0
    n_holdout: int = 5             # held-out normal runs (Isolation Forest threshold; in-sample FA)
    holdout_seed: int = 200
    holdout_h: float = 48.0
    n_calib: int = 5               # normal runs used ONLY to calibrate the twin detection thresholds
    calib_seed: int = 400
    calib_h: float = 48.0
    # Fresh normal test block, never looked at while choosing thresholds: headline false alarms.
    # 10 x 7 days = 70 days, so 0 alarms gives a 95 % upper bound of 3/70 per day (0.3 per week).
    n_test: int = 10
    test_seed: int = 600
    test_h: float = 168.0
    fault_seed: int = 1000         # fault runs: fault_seed + 1000 * onset index + 100 * fault index
    max_onsets: int = 2            # size of the fault seed block (onsets per campaign)
    max_seeds: int = 100           # runs per fault and onset at most
    history_seed: int = 7          # normal history the safe-time tau is learned from
    history_h: float = 24.0
    safetime_seed: int = 3000      # safe-time sweep: safetime_seed + 1000 * case index + offset
    # Cuts used ONLY to fit the empirical forecast-error margin: margin_seed + 1000 * case + offset.
    margin_seed: int = 6000
    max_cases: int = 3             # size of the safe-time / margin seed blocks (cases)
    # Target coverage of the empirical band [forecast - margin_lo, forecast + margin_hi] (choice):
    # the margins are the (1 + coverage) / 2 quantiles of the fitted errors on each side.
    margin_coverage: float = 0.90
    # Stream key of the ambient-probe noise (second entry of the generator seed, after the run seed).
    ambient_stream: int = 1
    safetime_onset_h: float = 12.0  # cut start before the offset (legacy step 5 sweep)
    # Long enough for the product of the 6 kg case to reach 8 degC on both twins (choice).
    safetime_cut_h: float = 8.0
    pcm_seed: int = 1              # PCM table runs (legacy step 3 used seed 1)
    pcm_pre_start_h: float = 4.0   # legacy step 3: duty before the cut is measured from 4 h on
    # Twin detection calibration by grid, in this order: for each (parameter, rule, candidates) the
    # first candidate (most sensitive first) with zero episodes of that rule on the calibration
    # NORMAL runs is kept.
    calibration: tuple[tuple[str, str, tuple[float, ...]], ...] = (
        ("k_event", "power_cut", (4.0, 5.0, 6.0, 7.0, 8.0, 10.0)),
        ("duty_rel", "fouled_condenser", (0.10, 0.15, 0.20, 0.25, 0.30)),
    )
    # Then the leak rule from the calibration NORMAL windows (6-h means of non-disturbed cycles):
    # tcond_ok_C = largest normal T_cond deviation + margin (capped at tcond_fault_C so the leak and
    # fouled rules stay disjoint); k_leak = largest normal min(duty z, pull-down z) among windows
    # with T_cond inside that band + margin. Both margins are ASSUMPTIONS.
    tcond_ok_margin_C: float = 0.5   # K
    k_leak_margin: float = 0.5       # robust sigmas

    def __post_init__(self) -> None:
        blocks = sorted(self.seed_blocks().items(), key=lambda kv: kv[1].start)
        for (n1, r1), (n2, r2) in zip(blocks, blocks[1:]):
            if r1.stop > r2.start:
                raise ValueError(f"seed blocks {n1} {r1} and {n2} {r2} overlap")

    def seed_blocks(self) -> dict[str, range]:
        """Seed range of every set of runs (v1 seeds; v2 base seeds lie inside the same ranges)."""
        cut_block = 1000 * self.max_cases
        return {
            "pcm": range(self.pcm_seed, self.pcm_seed + 1),
            "history": range(self.history_seed, self.history_seed + 1),
            "normal": range(self.normal_seed, self.normal_seed + self.n_normal),
            "holdout": range(self.holdout_seed, self.holdout_seed + self.n_holdout),
            "calib": range(self.calib_seed, self.calib_seed + self.n_calib),
            "test": range(self.test_seed, self.test_seed + self.n_test),
            "faults": range(self.fault_seed, self.fault_seed + 1000 * self.max_onsets),
            "safetime": range(self.safetime_seed, self.safetime_seed + cut_block),
            "margin": range(self.margin_seed, self.margin_seed + cut_block),
        }

    def calibration_order(self) -> list[str]:
        """Names of the calibrated DetectionConfig fields, in calibration order."""
        return [param for param, _, _ in self.calibration] + ["tcond_ok_C", "k_leak"]

    def calibration_key(self) -> tuple:
        """Every setting the threshold calibration depends on."""
        return (self.n_normal, self.normal_seed, self.normal_h, self.n_calib, self.calib_seed,
                self.calib_h, self.calibration, self.tcond_ok_margin_C, self.k_leak_margin)


ROOM = RoomParams()
FAULTS = FaultParams()
PCM = PCMParams()
LIMITS = Limits()
V2_PARAMS = V2Params()
PRODUCT_PROBE = ProductProbeConfig()
EVALUATION = EvaluationConfig()

#: Rule set of the device on the twin: legacy thresholds plus the direct-sensor gates (the
#: device logs a door contact and the mains state). Starting point of the twin calibration.
#: The defaults of DetectionConfig stay legacy-verbatim for the regression test.
TWIN_RULES = replace(DetectionConfig(), door_contact_gates_cycle_rule=True, mains_gates_cut_rule=True)

#: Detection thresholds for the v2 twin (summer ambient, defrost), output of
#: ``evaluation.calibrate_detection(twin="v2")`` on the calibration NORMAL runs only (seeds
#: ``EvaluationConfig.calib_seed``); never tuned on fault data. Reasons in docs/changes.md.
DETECTION_TWIN = replace(TWIN_RULES, k_event=4.0, duty_rel=0.20, tcond_ok_C=5.0, k_leak=1.24)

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


# =============== operations: restart study, impact scenarios, alerts ===============
@dataclass(frozen=True)
class RestartParams:
    """Restart of several rooms when the power comes back after a cut (``coldroom.restart``)."""

    # ASSUMPTION: a small food SME with 4 walk-in rooms on the same supply (no survey found).
    n_rooms: int = 4
    cut_h: float = FaultParams.cut_h   # h, cut length before the restart (task 9: 3 h)
    # ASSUMPTION: 60 s between compressor starts; much longer than one inrush, short against the
    # hours of recovery.
    delay_s: float = 60.0
    # source: research.md 4 and data/literature/walkin_ranges.csv row inrush_lra_ratio, Danfoss
    # datasheets [23],[24]: LRA / running current 20.0/3.37 = 5.9 [23], 20.8/2.76 = 7.5 [24]
    # (computed); midpoint (5.9 + 7.5)/2 = 6.7 (computed).
    inrush_factor: float = 6.7
    inrush_factor_range: tuple[float, float] = (5.9, 7.5)   # same source, for the sensitivity
    # ASSUMPTION: the locked-rotor current lasts 0.5 s; research.md gives no start duration. The
    # peaks do not depend on it while inrush_s < delay_s and < the 10 s twin step.
    inrush_s: float = 0.5
    # source: research.md 4 and walkin_ranges.csv row restore_demand_ratio, Bu et al. [25]:
    # undiversified/diversified demand at restoration 1.41-3.43 over 19 outages (residential,
    # HVAC dominated; no commercial-refrigeration value found). Used only as a plausibility check.
    restore_ratio_range: tuple[float, float] = (1.41, 3.43)
    demand_window_h: float = 1.0   # choice: post-restore mean demand is taken over this window
    pre_window_h: float = 6.0      # choice: pre-cut (diversified) mean demand window
    post_h: float = 6.0            # choice: simulated hours after the power comes back
    seed: int = 1                  # room i uses twin seed ``seed + i``
    # ASSUMPTION: per-room defrost offset of the "staggered defrost" variant; 30 min > the 20 min
    # defrost (V2Params.defrost_min), so no two rooms defrost at the same time.
    defrost_offset_min: float = 30.0


@dataclass(frozen=True)
class ImpactScenarioParams:
    """Extra inputs of the impact table: twin-room scenario, CO2 alternative, product at risk."""

    # source: research.md 5b, ref [29], IFI 2019 harmonised combined margin for energy-efficiency
    # projects, 404 gCO2/kWh; sensitivity alternative to ImpactAssumptions.co2_kg_per_kWh.
    co2_alt_kg_per_kWh: float = 0.404
    # ASSUMPTION: without monitoring a fouled condenser runs unnoticed 90 days a year (one
    # episode, found at the next quarterly service visit). Not sourced.
    fouled_unnoticed_days: float = 90.0
    # ASSUMPTION: with the monitor the owner cleans the condenser 1 day after fouling starts
    # (detection delay plus reaction). Replace with the evaluated detection delay when reported.
    detect_delay_days: float = 1.0
    # Sensitivity of the twin-room saving to the unnoticed period (days; ASSUMPTIONS, not sourced).
    unnoticed_days_sensitivity: tuple[float, ...] = (30.0, 90.0, 180.0)
    # Optional OWNER INPUT: value of the stock in one room (TND). None = not given; then only the
    # break-even stock value is reported (research.md 5c found no published food-loss figure).
    stock_value_TND: float | None = None
    twin_runs: int = 5            # choice: v2 twin runs averaged for the kWh/day
    twin_seed: int = 500           # choice: seed of those runs (block not used elsewhere)
    twin_hours: float = 24.0       # h, length of each run (one day)
    months_per_year: float = 12.0


@dataclass(frozen=True)
class AlertConfig:
    """Thresholds of the contract alerts (docs/interfaces.md) built by ``coldroom.alerts``."""

    door_alarm_s: float = 120.0       # source: docs/interfaces.md 2.3, door_alarm = door open > 2 min
    no_cooling_margin_C: float = 2.0  # source: docs/interfaces.md 2.3, T_room > setpoint + 2 degC
    no_cooling_s: float = 600.0       # source: docs/interfaces.md 2.3, ... for 10 min
    # ASSUMPTION: safe_time_low when less than 30 min of safe time is left; the Group 4 brief's
    # message reads "about 30 minutes of safe time left".
    safe_time_low_min: float = 30.0
    dedup_s: float = 900.0            # source: docs/interfaces.md 2.4, de-duplication rule
    # Window of the compressor duty quoted in the fouled-condenser message (same as the detection
    # drift window, DetectionConfig.window_h).
    duty_window_h: float = DetectionConfig.window_h
    m_ice_kg: float = 0.0             # kg of ice in the room, used by the safe-time forecast
    # ASSUMPTION: a defrost (compressor forced off, heater on) is recognised by the evaporator
    # probe reading more than 1 degC above the room air; those rows are not no_cooling. Without
    # it every timer defrost of the v2 twin (20 min > 10 min) raises a false no_cooling.
    defrost_evap_above_C: float = 1.0
    # ASSUMPTION: a defrost-like run (above) is excused for at most 30 min = the twin's timer
    # defrost (V2Params.defrost_min, 20 min) + 10 min drip time (ASSUMPTION). A heater stuck on
    # longer stops being excused, so no_cooling can still fire.
    defrost_max_min: float = V2Params.defrost_min + 10.0


IMPACT = ImpactAssumptions()
IMPACT_SCENARIOS = ImpactScenarioParams()
RESTART = RestartParams()
ALERTS = AlertConfig()


# =============== report: scripts/run_all.py and the figure style ===============
#: Okabe-Ito palette (colour-blind safe), the colour cycle of every figure.
OKABE_ITO = ("#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#000000", "#F0E442")


@dataclass(frozen=True)
class ReportConfig:
    """Sizes, seeds and figure style of ``scripts/run_all.py`` (choices, not physics).

    ``fa_test_seed``: the headline false alarms are counted on a NEW normal block that was
    never looked at (the earlier test block, seeds ``EvaluationConfig.test_seed`` = 600, was
    inspected while debugging the detection rules). Same size as that block (10 x 7 days).
    The ``quick_*`` settings are the CI run (``--quick``): fewer seeds, shorter blocks.
    """

    fa_test_seed: int = 700
    n_seeds: int = 20                          # fault runs per fault and onset
    # Fault onsets (h from midnight of day 1): noon (FaultParams.onset_h) and midnight, so the
    # campaign covers both phases of the daily ambient cycle (choice).
    onsets_h: tuple[float, ...] = (12.0, 24.0)
    # Sensitivity row of the leak detection: runs last 48 h after the onset instead of 36 h (the
    # headline window). No longer window: past about 30 % capacity loss (day 2 of a leak) the
    # leak power model is extrapolated beyond the NIST [18] data.
    leak_window_h: float = 48.0
    offsets_min: tuple[int, ...] = tuple(range(0, 80, 5))   # safe-time sweep: cut-start offsets
    ablation_seeds: int = 3                    # fault runs per fault in each ablation row
    # Demo / dashboard scenario files (data/generated): same seed as the PCM table runs. These
    # files feed no statistic.
    scenario_seed: int = 1
    quick_seeds: int = 3
    quick_onsets_h: tuple[float, ...] = (12.0,)
    quick_n_test: int = 2
    quick_test_h: float = 48.0
    quick_offsets_min: tuple[int, ...] = (0, 30)
    # CI: no v1 comparison rows (the v1 calibration is the slowest step); the full run has them.
    quick_ablation_variants: tuple[str, ...] = ("v2",)
    quick_ablation_seeds: int = 1
    # fig 7: literature curves drawn (same source and time scale; without PCM, with the room + PCM fit)
    fig7_curves: tuple[str, ...] = ("KY22-F6a-no_PCM", "KY22-F6a-water_800_mL")
    # figure style (coldroom.plotstyle)
    font_size: int = 11
    dpi: int = 150
    fig_w_in: float = 6.4                      # figure width (inch); readable at half-page width
    fig_h_in: float = 3.8                      # height of a one-row figure (inch)
    trace_h: float = 6.0                       # hours of normal operation shown in fig2
    restart_zoom_min: float = 10.0             # minutes after power back in the fig8 zoom panel


REPORT = ReportConfig()
