import numpy as np, pandas as pd
import matplotlib.pyplot as plt

dt = 10.0                                  # time step, s
C, UA, Qc = 400e3, 15.0, 700.0             # J/K, W/K, W
T_out, T_set, band = 25.0, 3.0, 1.0
T, on, rows = T_set, False, []

for k in range(int(24 * 3600 / dt)):       # simulate 24 hours
    if T > T_set + band:   on = True       # thermostat logic
    elif T < T_set - band: on = False
    Q = UA * (T_out - T) - (Qc if on else 0.0)
    T += Q * dt / C
    rows.append((k * dt, T, int(on)))

df = pd.DataFrame(rows, columns=["t_s", "T_room", "compressor_on"])

# ---------- ADDED: cycle detection (run-length encoding of the ON/OFF signal) ----------
s = df["compressor_on"].to_numpy()
edges = np.r_[0, np.flatnonzero(np.diff(s)) + 1, len(s)]   # indices where state changes
durations = np.diff(edges) * dt                            # length of each ON or OFF run, s
states = s[edges[:-1]]                                     # state (0/1) of each run

# ---------- ADDED: discard first and last runs (incomplete) ----------
durations, states = durations[1:-1], states[1:-1]

t_on_all  = durations[states == 1]
t_off_all = durations[states == 0]

# ---------- ADDED: statistics ----------
t_on, t_off = t_on_all.mean(), t_off_all.mean()
duty = t_on / (t_on + t_off)

print(f"Complete ON periods : {len(t_on_all)},  OFF periods: {len(t_off_all)}")
print(f"Mean ON time  : {t_on/60:.1f} min  (std {t_on_all.std()/60:.2f} min)")
print(f"Mean OFF time : {t_off/60:.1f} min  (std {t_off_all.std()/60:.2f} min)")
print(f"Cycle period  : {(t_on+t_off)/60:.1f} min")
print(f"Duty cycle    : {duty:.3f}")

# ---------- ADDED: regularity check ----------
cv_on, cv_off = t_on_all.std() / t_on, t_off_all.std() / t_off
print("Regular cycling:", "YES" if max(cv_on, cv_off) < 0.05 else "NO",
      f"(CV on={cv_on:.3f}, off={cv_off:.3f})")

# ---------- ADDED: analytical cross-check (exact first-order solution) ----------
tau = C / UA
T_hi, T_lo = T_set + band, T_set - band
t_on_th  = tau * np.log((T_hi - (T_out - Qc/UA)) / (T_lo - (T_out - Qc/UA)))
t_off_th = tau * np.log((T_out - T_lo) / (T_out - T_hi))
print(f"Theory: ON {t_on_th/60:.1f} min, OFF {t_off_th/60:.1f} min, "
      f"duty {t_on_th/(t_on_th+t_off_th):.3f}  (UA*(T_out-T_set)/Qc = {UA*(T_out-T_set)/Qc:.3f})")

# ---------- ADDED: improved plot (band limits + ON shading) ----------
fig, ax = plt.subplots(figsize=(10, 4))
ax.plot(df.t_s / 3600, df.T_room, label="T_room")
ax.axhline(T_hi, ls="--", c="gray"); ax.axhline(T_lo, ls="--", c="gray")
ax.fill_between(df.t_s / 3600, T_lo - 0.3, T_hi + 0.3, where=df.compressor_on == 1,
                alpha=0.15, color="tab:blue", label="compressor ON")
ax.set_xlabel("time [h]"); ax.set_ylabel("T [°C]"); ax.legend()
plt.show()