"""
Cold-Room Guardian - Group 2 - STEP 3: PCM (merged version)

Standalone file. Same power cut simulated with no PCM, 3 kg and 6 kg of ice.
The PCM is an enthalpy-method node that
  - exchanges heat with the room all the time (not only during the cut),
  - is re-frozen by the evaporator when the compressor runs (also after the cut),
  - starts slightly sub-cooled (-3 C).
Outputs: one CSV per case in data/processed (same names/columns as before, so steps
4-5 keep working), a summary table and a figure.

Requirements: pip install numpy pandas matplotlib
Run:          python step3_pcm.py
Import:       from step3_pcm import simulate_pcm   (nothing runs on import)
"""
import os
import numpy as np, pandas as pd
import matplotlib.pyplot as plt

# ======================= COMMON parameters (same as steps 1-2) =======================
dt = 10.0                          # time step, s
C, UA, Qc = 400e3, 15.0, 700.0     # J/K, W/K, W
T_out, T_set, band = 25.0, 3.0, 1.0
T_lim = 4.0                        # product safety limit (dairy), C

# secondary signals (evaporator, condenser, current, sensor noise)
TE_ON, TC_ON, I_ON = -8.0, 37.0, 1.2
TAU_E, TAU_C = 60.0, 180.0         # lag of evaporator / condenser probes, s
NOISE_T, NOISE_I = 0.05, 0.03

START = pd.Timestamp("2026-11-26 00:00:00")
DATA = "data/processed"

# ======================= STEP 3 parameters =======================
PCM_DURATION_H, PCM_ONSET_H, PCM_CUT_H = 24, 12, 4.0   # 4 h cut at 12 h
T_lim2 = 8.0                       # secondary threshold (ASSUMPTION: less sensitive products)

T_melt, Lf = 0.0, 334e3            # melting point (C), latent heat (J/kg)
c_ice, c_water = 2100.0, 4186.0    # specific heats, J/(kg K)
T_pcm0 = -3.0                      # ice starts slightly below 0 C
h_per_kg = 10.0                    # ASSUMPTION: room <-> PCM exchange, W/K per kg of ice
h_ev_per_kg = 40.0 / 3             # ASSUMPTION: PCM <-> evaporator (refreezing), W/K per kg
CASES = {"no_pcm": 0.0, "pcm_3kg": 3.0, "pcm_6kg": 6.0}


# ======================= model =======================
def pcm_state(H, m):
    """Enthalpy method. H = 0 is ice at exactly 0 C (fully frozen).
    Returns (T_pcm, melted fraction)."""
    if H < 0:                                   # solid, sub-cooled
        return H / (m * c_ice), 0.0
    if H <= m * Lf:                             # melting plateau
        return T_melt, H / (m * Lf)
    return (H - m * Lf) / (m * c_water), 1.0    # liquid, warming up


def simulate_pcm(m_pcm, seed=1, onset_h=None, hours=PCM_DURATION_H, cut_h=PCM_CUT_H):
    """Power cut starting at `onset_h` hours (default PCM_ONSET_H), lasting `cut_h` hours,
    with `m_pcm` kg of ice in the room (0 = no PCM). Measured signals contain noise; the
    thermostat and the ground truth (T_room_true) use the true temperature."""
    if m_pcm < 0:
        raise ValueError("m_pcm must be >= 0")
    rng = np.random.default_rng(seed)
    hp, hev = h_per_kg * m_pcm, h_ev_per_kg * m_pcm          # W/K
    T, on = T_set, False
    H = m_pcm * c_ice * T_pcm0                               # initial enthalpy (-3 C)
    Te, Tc = T_set, T_out
    t_cut = (PCM_ONSET_H if onset_h is None else onset_h) * 3600
    rows = []
    for k in range(int(hours * 3600 / dt)):
        t = k * dt
        cut = t_cut <= t < t_cut + cut_h * 3600

        # thermostat; the power cut forces s(t) = 0
        if T > T_set + band:   on = True
        elif T < T_set - band: on = False
        s = 0 if cut else int(on)

        # PCM node: heat from the room, refreezing through the evaporator
        if m_pcm > 0:
            Tp, frac = pcm_state(H, m_pcm)
            q_room_pcm = hp * (T - Tp)                                    # room -> PCM, W
            q_ev_pcm = min(hev * max(Tp - TE_ON, 0.0), Qc) if s else 0.0  # PCM -> evaporator, W
        else:
            Tp, frac, q_room_pcm, q_ev_pcm = np.nan, 0.0, 0.0, 0.0

        # room energy balance (capacity used to refreeze the PCM is not available to the room)
        q_cool_room = (Qc - q_ev_pcm) if s else 0.0
        T += (UA * (T_out - T) - q_room_pcm - q_cool_room) * dt / C
        H += (q_room_pcm - q_ev_pcm) * dt

        # evaporator, condenser, current
        Te += ((TE_ON if s else T) - Te) * dt / TAU_E
        Tc += ((TC_ON if s else T_out + 2.0) - Tc) * dt / TAU_C

        rows.append((START + pd.to_timedelta(t + dt, unit="s"), t + dt,
                     T + rng.normal(0, NOISE_T), Te + rng.normal(0, NOISE_T),
                     Tc + rng.normal(0, NOISE_T), s,
                     I_ON + rng.normal(0, NOISE_I) if s else 0.0,
                     Tp, frac, T))
    return pd.DataFrame(rows, columns=[
        "timestamp", "t_s", "T_room", "T_evap", "T_cond", "compressor_on",
        "current_A", "T_pcm", "melt_frac", "T_room_true"])


# ======================= metrics =======================
def cut_metrics(df, name, m, onset_h=PCM_ONSET_H, cut_h=PCM_CUT_H):
    """Safe times, PCM state and recovery for one case."""
    t0, t1 = onset_h * 3600, (onset_h + cut_h) * 3600
    cut = df[(df.t_s >= t0) & (df.t_s < t1)]

    def first_exceed(th):                                    # minutes after the cut start
        seg = cut[cut.T_room_true > th]
        return (seg.t_s.iloc[0] - t0) / 60 if len(seg) else np.nan

    melted = cut[cut.melt_frac >= 1.0]
    back = df[(df.t_s >= t1) & (df.T_room_true <= T_set + band)]
    pre = df[(df.t_s >= 4 * 3600) & (df.t_s < t0)]           # normal operation before the cut
    return dict(
        case=name, pcm_kg=m,
        T_start_cut=cut.T_room_true.iloc[0],                 # depends on the thermostat phase!
        safe_time_min=first_exceed(T_lim),                   # until T > 4 C
        safe_time_8C_min=first_exceed(T_lim2),               # until T > 8 C
        full_melt_min=(melted.t_s.iloc[0] - t0) / 60 if len(melted) else np.nan,
        melt_frac_end_cut=cut.melt_frac.iloc[-1],
        T_end_of_cut=cut.T_room_true.iloc[-1],
        recovery_h=(back.t_s.iloc[0] - t1) / 3600 if len(back) else np.nan,
        duty_before_cut=pre.compressor_on.mean())


# ======================= plot =======================
def plot_cases(data, path="step3_pcm.png"):
    fig, ax = plt.subplots(2, 1, figsize=(10, 7), sharex=True,
                           gridspec_kw={"height_ratios": [3, 1]})
    colors = {"no_pcm": "tab:blue", "pcm_3kg": "tab:orange", "pcm_6kg": "tab:green"}
    for name, m in CASES.items():
        d = data[name]
        h = (d.t_s - PCM_ONSET_H * 3600) / 3600            # hours since the cut began
        lab = "no PCM" if m == 0 else f"{m:.0f} kg of ice"
        ax[0].plot(h, d.T_room_true, c=colors[name], label=lab)
        if m > 0:
            ax[1].plot(h, d.melt_frac, c=colors[name], label=lab)
    ax[0].axhline(T_lim, c="r", ls="--", lw=0.8, label=f"safety limit {T_lim:.0f} °C")
    ax[0].axhline(T_lim2, c="k", ls=":", lw=0.8, label=f"{T_lim2:.0f} °C (assumption)")
    ax[0].axvspan(0, PCM_CUT_H, color="grey", alpha=0.12, label="power cut")
    ax[0].set(xlim=(-0.5, 10), ylabel="Room temperature (°C)",
              title=f"Power cut ({PCM_CUT_H:.0f} h): room temperature with and without PCM")
    ax[0].legend()
    ax[1].axvspan(0, PCM_CUT_H, color="grey", alpha=0.12)
    ax[1].set(xlabel="Time since the cut began (h)", ylabel="PCM melted fraction")
    ax[1].legend()
    plt.tight_layout()
    plt.savefig(path, dpi=130)
    plt.show()


# ======================= main =======================
def main():
    os.makedirs(DATA, exist_ok=True)
    data, summary = {}, []
    for name, m in CASES.items():
        df = simulate_pcm(m)
        data[name] = df
        df.drop(columns=["T_room_true"]).to_csv(
            f"{DATA}/power_cut_{name}.csv", index=False, float_format="%.3f")
        summary.append(cut_metrics(df, name, m))
    summary = pd.DataFrame(summary).round(2)
    print("\nSTEP 3")
    print(summary.to_string(index=False))
    print("\nNote: the cut starts at a different point of the thermostat cycle in each case "
          "(see T_start_cut),\nso safe_time depends on that phase. Step 5 sweeps the start "
          "time to get a fair average.")
    summary.to_csv(f"{DATA}/step3_summary.csv", index=False)
    plot_cases(data)


if __name__ == "__main__":
    main()
