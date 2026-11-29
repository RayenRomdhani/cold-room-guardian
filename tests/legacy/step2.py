"""
Cold-Room Guardian - Group 2 - STEP 2: Faults and events (merged version)

Standalone file. Simulates 5 scenarios (normal, fouled condenser, refrigerant leak,
door left open, power cut) on a lumped cold-room model, exports one CSV per scenario
to data/processed (same format as before, so steps 3-5 keep working) and prints/plots
a summary.

Requirements: pip install numpy pandas matplotlib
Run:          python step2_faults_events.py
Import:       from step2_faults_events import simulate_faults   (nothing runs on import)
"""
import os
import numpy as np, pandas as pd
import matplotlib.pyplot as plt

# ======================= COMMON parameters (same as step 1) =======================
dt = 10.0                          # time step, s
C, UA, Qc = 400e3, 15.0, 700.0     # J/K, W/K, W
T_out, T_set, band = 25.0, 3.0, 1.0
T_lim = 4.0                        # product safety limit (dairy), C

# secondary signals (evaporator, condenser, current, sensor noise)
TE_ON, TC_ON, I_ON = -8.0, 37.0, 1.2
TAU_E, TAU_C = 60.0, 180.0         # lag of evaporator / condenser probes, s
NOISE_T, NOISE_I = 0.05, 0.03      # sensor noise (std): temperatures (C), current (A)

START = pd.Timestamp("2026-11-26 00:00:00")
DATA = "data/processed"

# ======================= STEP 2 parameters =======================
DURATION_H, ONSET_H = 48, 12       # simulated duration, fault/event start (h)

FOUL_LOSS, FOUL_DTCOND = 0.15, 9.0  # fouled condenser: -15 % Qc, T_cond +9 C (8-10)
LEAK_PER_H = 0.01                   # leak: -1 % Qc per hour of compressor operation
LEAK_EVAP_RISE = 20.0               # leak: T_evap rises by 20 * (fraction of Qc lost)
DOOR_Q, DOOR_MIN = 400.0, 30        # door open: 400 W (300-500) during 30 min
CUT_H = 3.0                         # power cut duration: 3 h (2-4)

SCENARIOS = ["normal", "fouled_condenser", "refrigerant_leak",
             "door_open", "power_cut"]


# ======================= simulation =======================
def simulate_faults(scenario="normal", hours=DURATION_H, onset_h=ONSET_H, seed=1):
    """Simulate one scenario. The fault/event starts at `onset_h` (hours), so the
    first part of every run is normal operation (useful as a reference).

    Measured signals (T_room, T_evap, T_cond, current_A) contain sensor noise; the
    thermostat uses the true temperature. Ground truth is kept in T_room_true and
    fault_active (do not use them as inputs of the detection algorithms)."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario '{scenario}', choose from {SCENARIOS}")
    if scenario != "normal" and onset_h >= hours:
        raise ValueError("onset_h must be smaller than the simulated duration")

    rng = np.random.default_rng(seed)
    onset = onset_h * 3600
    T, on = T_set, False
    Te, Tc, hours_on = T_set, T_out, 0.0
    rows = []

    for k in range(int(hours * 3600 / dt)):
        t = k * dt
        active = scenario != "normal" and t >= onset
        cut = scenario == "power_cut" and onset <= t < onset + CUT_H * 3600
        door = scenario == "door_open" and onset <= t < onset + DOOR_MIN * 60

        # thermostat logic (hysteresis); a power cut forces s(t) = 0
        if T > T_set + band:   on = True
        elif T < T_set - band: on = False
        s = 0 if cut else int(on)

        # faults
        qc, cond_off, loss = Qc, 0.0, 0.0
        if active and scenario == "fouled_condenser":
            qc, cond_off = Qc * (1 - FOUL_LOSS), FOUL_DTCOND
        if active and scenario == "refrigerant_leak":
            loss = min(LEAK_PER_H * hours_on, 0.9)       # grows with cumulated run time
            qc = Qc * (1 - loss)
            hours_on += s * dt / 3600
        q_door = DOOR_Q if door else 0.0

        # energy balance (explicit Euler)
        Q = UA * (T_out - T) - s * qc + q_door
        T += Q * dt / C

        # evaporator and condenser probes: first-order lag towards their target
        Te += ((TE_ON + LEAK_EVAP_RISE * loss if s else T) - Te) * dt / TAU_E
        Tc += ((TC_ON + cond_off if s else T_out + 2.0) - Tc) * dt / TAU_C

        rows.append((START + pd.to_timedelta(t + dt, unit="s"), t + dt,
                     T + rng.normal(0, NOISE_T), Te + rng.normal(0, NOISE_T),
                     Tc + rng.normal(0, NOISE_T), s,
                     I_ON + rng.normal(0, NOISE_I) if s else 0.0,
                     int(door), T_out, int(active), scenario, T))
    return pd.DataFrame(rows, columns=[
        "timestamp", "t_s", "T_room", "T_evap", "T_cond", "compressor_on",
        "current_A", "door_open", "T_out", "fault_active", "scenario",
        "T_room_true"])


# ======================= analysis helpers =======================
def cycles_of(df):
    """Complete ON+OFF cycles: start_s, t_on_s, t_off_s, duty."""
    ch = df["compressor_on"].diff()
    on_s = df.loc[ch == 1, "t_s"].to_numpy()
    off_s = df.loc[ch == -1, "t_s"].to_numpy()
    out = []
    for i in range(len(on_s) - 1):
        t_off = off_s[off_s > on_s[i]][0]
        t_on_d, t_off_d = t_off - on_s[i], on_s[i + 1] - t_off
        out.append((on_s[i], t_on_d, t_off_d, t_on_d / (t_on_d + t_off_d)))
    return pd.DataFrame(out, columns=["start_s", "t_on_s", "t_off_s", "duty"])


def summarize(df, scenario, onset_h=ONSET_H, hours=DURATION_H):
    """Before / after comparison of one scenario (one row)."""
    onset = onset_h * 3600
    cyc = cycles_of(df)
    before = cyc[cyc.start_s < onset]
    after = cyc[cyc.start_s >= onset]
    if scenario == "refrigerant_leak":                   # slow drift: look at the last 6 h
        after = cyc[cyc.start_s >= (hours - 6) * 3600]
    run = df.compressor_on == 1
    return dict(
        scenario=scenario,
        ON_before_min=before.t_on_s.mean() / 60, ON_after_min=after.t_on_s.mean() / 60,
        duty_before=before.duty.mean(), duty_after=after.duty.mean(),
        Tcond_before=df[(df.t_s < onset) & run].T_cond.mean(),
        Tcond_after=df[(df.t_s >= onset) & run].T_cond.mean(),
        T_max=df.T_room_true.max())


def true_safe_time(df, t0, duration_s):
    """Minutes from the start of a power cut until T_room_true exceeds T_lim."""
    seg = df[(df.t_s >= t0) & (df.t_s < t0 + duration_s)]
    hit = seg[seg.T_room_true > T_lim]
    t_hit = (hit.t_s.iloc[0] - t0) / 60 if len(hit) else float("nan")
    return seg.T_room_true.iloc[0], t_hit, seg.T_room_true.iloc[-1]


# ======================= plots =======================
def plot_scenarios(data, path="step2_scenarios.png"):
    fig, axs = plt.subplots(len(SCENARIOS), 1, figsize=(11, 14), sharex=True)
    for ax, sc in zip(axs, SCENARIOS):
        d = data[sc]
        ax.plot(d.t_s / 3600, d.T_room, lw=0.7)
        ax.axhline(T_set + band, ls="--", c="gray", lw=0.7)
        ax.axhline(T_set - band, ls="--", c="gray", lw=0.7)
        ax.fill_between(d.t_s / 3600, d.T_room.min() - 0.3, d.T_room.max() + 0.3,
                        where=d.compressor_on == 1, alpha=0.15, color="tab:blue",
                        label="compressor ON")
        ax.axvline(ONSET_H, c="r", ls="--", lw=0.8, label="fault/event start")
        ax.set(ylabel="T_room (°C)", title=sc.replace("_", " "))
        ax.legend(loc="upper right", fontsize=7)
    axs[-1].set_xlabel("Time (h)")
    plt.tight_layout()
    plt.savefig(path, dpi=120)
    plt.show()


def plot_duty(data, path="step2_duty.png"):
    fig, ax = plt.subplots(figsize=(10, 4))
    for sc in ["normal", "fouled_condenser", "refrigerant_leak"]:
        c = cycles_of(data[sc])
        ax.plot(c.start_s / 3600, c.duty, "o-", ms=3, label=sc.replace("_", " "))
    ax.axvline(ONSET_H, c="r", ls="--", lw=0.8)
    ax.set(xlabel="Time (h)", ylabel="Duty cycle per cycle",
           title="Duty cycle: normal vs fouled condenser vs refrigerant leak")
    ax.legend()
    plt.tight_layout()
    plt.savefig(path, dpi=130)
    plt.show()


# ======================= main =======================
def main():
    os.makedirs(DATA, exist_ok=True)
    data, summary = {}, []
    for sc in SCENARIOS:
        df = simulate_faults(sc)
        data[sc] = df
        df.drop(columns=["T_room_true"]).to_csv(
            f"{DATA}/{sc}.csv", index=False, float_format="%.3f")
        summary.append(summarize(df, sc))

    summary = pd.DataFrame(summary).round(2)
    print("STEP 2")
    print(summary.to_string(index=False))
    summary.to_csv(f"{DATA}/step2_summary.csv", index=False)

    # sanity check against theory: duty = UA (T_out - T_set) / Qc
    print(f"\nTheory duty: normal = {UA*(T_out-T_set)/Qc:.3f}, "
          f"fouled condenser = {UA*(T_out-T_set)/(Qc*(1-FOUL_LOSS)):.3f}")

    # true safe time during the power cut (until T > T_lim)
    T0, t_hit, T_end = true_safe_time(data["power_cut"], ONSET_H * 3600, CUT_H * 3600)
    print(f"Power cut: T at start = {T0:.2f} C, {T_lim:.0f} C reached after "
          f"{t_hit:.1f} min, T at end = {T_end:.1f} C")

    plot_scenarios(data)
    plot_duty(data)


if __name__ == "__main__":
    main()
