"""
Cold-room safe-time estimation (Step 5), merged version - works on any CSV in the common format.

Safe time = minutes from the start of a power cut until the room reaches T_lim.

Methods
-------
  M1  linear extrapolation of the warming rate measured in the first minutes of the cut.
  M2  physical model with tau = C/UA learned from PAST data and an ASSUMED PCM conductance
      (UA_pcm per kg of ice). Without PCM it is the closed form tau*ln((T_out-T0)/(T_out-T_lim)).
      With PCM the room + ice/water system is integrated (melting phase, then warming water).
  M3  same model, but the PCM conductance hp is IDENTIFIED from the first minutes of the cut
      (least-squares fit of the model to the window), so UA_pcm need not be known in advance.
  Mc  conservative estimate = min(M2, M3).
  Reference = first time the MEASURED room temperature (3-min median filter) crosses T_lim.
  Error = estimate - reference, in minutes (positive = optimistic = unsafe side).

Usage
-----
  python safetime.py                       # demo on the built-in simulator (incl. sweep)
  python safetime.py --selftest            # regression tests

  python safetime.py --history normal_no_pcm.csv \
      --cut "name=no PCM,path=cut0.csv,start=14" \
      --cut "name=3 kg ice,path=cut3.csv,start=14,pcm=3" [--t-lim 8] [--C 400000]

  --cut keys: name, path (required) | start = cut start in hours from the first row (otherwise the
              power_ok column, otherwise automatic detection) | pcm = kg of ice (default 0) |
              history = CSV used to learn tau for this case (default: --history)
  --history : recording of the room WITHOUT PCM (normal cycles, optionally a past power cut).
              tau is a property of the room; ice distorts the OFF phases. If omitted, the pre-cut
              part of each cut file is used (fine for the no-PCM case, biased with PCM).

Inputs you must state in the report: C (thermal capacity of the room, J/K), T_out (column or --t-out),
and, for M2 only, UA_pcm per kg (default 20/3 W/K/kg = Step 3 model). M3 does not need UA_pcm but needs C.
"""
import argparse, os, sys, tempfile, warnings
from dataclasses import dataclass, fields, replace
import numpy as np
import pandas as pd


@dataclass
class Config:
    t_lim: float = 8.0           # degC, safety limit
    t_out: float = 25.0          # degC, used when the CSV has no T_out column
    C: float = 400e3             # J/K, thermal capacity of the room (from calibration)
    ua_pcm_kg: float = 20.0 / 3  # W/K per kg of ice, ASSUMED value used by M2
    ua_pcm_unc: float = 0.2      # +-20 % uncertainty band on UA_pcm for M2
    t_melt: float = 0.0          # degC
    lf: float = 334e3            # J/kg latent heat of fusion
    c_water: float = 4.18e3      # J/kg/K
    window_min: float = 10.0     # minutes of the cut used by M1 and M3
    tau_skip_s: float = 120.0    # ignore the first seconds of each OFF phase / cut
    tau_min_len_s: float = 600.0 # shortest OFF phase used for tau
    tau_min_phases: int = 3
    tau_source: str = "auto"     # auto | cycles | cut
    min_run_s: float = 0.0       # debounce, 0 = auto: max(60 s, 3 dt)
    gap_factor: float = 5.0
    sim_dt: float = 5.0          # s, step of the forward model
    max_sim_h: float = 16.0      # forward model gives up after this long (estimate = inf)


ALIASES = {
    "T_room":        ["T_room", "T", "T_air", "T_int", "temp_room", "temperature", "T_chamber"],
    "T_out":         ["T_out", "T_amb", "T_ambient", "T_ext", "T_outside"],
    "compressor_on": ["compressor_on", "s", "comp_on", "compressor", "compressor_state", "state", "on"],
    "current_A":     ["current_A", "current", "I", "I_A", "I_comp", "compressor_current"],
    "power_ok":      ["power_ok", "mains_ok", "grid_ok", "power_available", "power_on"],
}
TIME_ALIASES = [("t_s", 1), ("time_s", 1), ("seconds", 1), ("t_min", 60), ("time_min", 60),
                ("t_h", 3600), ("time_h", 3600), ("time", 1), ("t", 1), ("timestamp", None), ("datetime", None)]


# =============== loading ===============
def _find(df, names, exclude=()):
    low = {c.strip().lower(): c for c in df.columns if c not in exclude}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    return None


def _to_time(raw):
    for name, factor in TIME_ALIASES:
        col = _find(raw, [name])
        if col is None:
            continue
        num = pd.to_numeric(raw[col], errors="coerce")
        if num.notna().mean() > 0.9:
            return num * (factor or 1), col
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            dt = pd.to_datetime(raw[col], errors="coerce")
        if dt.notna().mean() > 0.9:
            return (dt - dt.dropna().iloc[0]).dt.total_seconds(), col
    raise ValueError(f"no time column (looked for {[n for n, _ in TIME_ALIASES]})")


def _parse_state(series):
    txt = series.astype(str).str.strip().str.lower()
    m = txt.map({"true": 1, "false": 0, "on": 1, "off": 0, "yes": 1, "no": 0})
    return m.fillna(pd.to_numeric(series, errors="coerce"))


def _debounce(s, t, min_s):
    s = s.astype(int).copy()
    for _ in range(5):
        edges = np.r_[0, np.flatnonzero(np.diff(s)) + 1, len(s)]
        changed = False
        for i in range(1, len(edges) - 2):
            a, b = edges[i], edges[i + 1]
            if t[b] - t[a] < min_s:
                s[a:b] = s[a - 1]
                changed = True
        if not changed:
            break
    return s


def load_csv(path, cfg):
    """t (s from first row), T_room, T_out (column or constant), compressor_on, power_ok (NaN if absent), seg."""
    raw = pd.read_csv(path)
    try:
        t, tcol = _to_time(raw)
    except ValueError as e:
        raise ValueError(f"{path}: {e}")
    used = {tcol}

    def pick(role):
        col = _find(raw, ALIASES[role], used)
        if col is not None:
            used.add(col)
        return col

    def num(role):
        col = pick(role)
        return pd.to_numeric(raw[col], errors="coerce") if col else pd.Series(np.nan, index=raw.index)

    if _find(raw, ALIASES["T_room"], used) is None:
        raise ValueError(f"{path}: no room temperature column (looked for {ALIASES['T_room']})")
    d = pd.DataFrame({"t": t.to_numpy(float), "T_room": num("T_room"), "T_out": num("T_out")})
    ccol, icol = pick("compressor_on"), pick("current_A")
    I = pd.to_numeric(raw[icol], errors="coerce") if icol else pd.Series(np.nan, index=raw.index)
    if ccol is not None:
        d["compressor_on"] = (_parse_state(raw[ccol]).ffill().fillna(0) > 0.5).astype(int)
    elif icol is not None:
        d["compressor_on"] = (I.fillna(0) > 0.5 * np.nanpercentile(I, 95)).astype(int)
        warnings.warn(f"{path}: compressor state derived from the current (> 50 % of the 95th percentile)")
    else:
        raise ValueError(f"{path}: need a compressor state column or a current column")
    pcol = pick("power_ok")
    d["power_ok"] = pd.to_numeric(raw[pcol], errors="coerce") if pcol else np.nan

    d = d[d.t.notna() & d.T_room.notna()].sort_values("t").drop_duplicates("t").reset_index(drop=True)
    if len(d) < 20:
        raise ValueError(f"{path}: fewer than 20 usable rows")
    d["t"] -= d.t.iloc[0]
    dt = float(np.median(np.diff(d.t)))
    d["compressor_on"] = _debounce(d.compressor_on.to_numpy(), d.t.to_numpy(), cfg.min_run_s or max(60.0, 3 * dt))
    d["seg"] = np.r_[0, np.cumsum(np.diff(d.t) > cfg.gap_factor * dt)]
    d.attrs["has_tout"] = bool(d.T_out.notna().any())
    d["T_out"] = d.T_out.interpolate(limit_direction="both") if d.attrs["has_tout"] else cfg.t_out
    d.attrs["dt"] = dt
    return d


# =============== cut start / end ===============
def _runs(s):
    return np.r_[0, np.flatnonzero(np.diff(s)) + 1, len(s)]


def _auto_cut(df):
    """First OFF run much longer than the typical one. The cut is dated at the moment the compressor
    SHOULD have restarted (room reaches the usual restart temperature), i.e. a worst-case thermostat phase."""
    t, T, s = df.t.to_numpy(), df.T_room.to_numpy(), df.compressor_on.to_numpy()
    e = _runs(s)
    offs = [(e[i], min(e[i + 1], len(t) - 1)) for i in range(len(e) - 1) if s[e[i]] == 0]
    dur = np.array([t[b] - t[a] for a, b in offs])
    if len(dur) < 3:
        raise ValueError("no power cut found automatically: pass start=<hours>")
    med = np.median(dur[1:-1]) if len(dur) > 3 else np.median(dur)
    big = [k for k, d in enumerate(dur) if d > max(3 * med, 1800.0)]
    if not big:
        raise ValueError("no power cut found automatically: pass start=<hours>")
    a, b = offs[big[0]]
    starts = [t_i for t_i in e[1:-1] if s[t_i] == 1 and t_i < a]
    if len(starts) < 3:
        return float(t[a]), "automatic (start of the long OFF run; too few cycles before it for a better estimate)"
    t_on_level = float(np.median(T[starts]))
    hit = np.flatnonzero(T[a:b + 1] > t_on_level)
    return (float(t[a + hit[0]]), "automatic (moment the compressor should have restarted)") if len(hit) \
        else (float(t[a]), "automatic (start of the long OFF run)")


def find_cut(df, cfg, start_h=None):
    """(t_cut_start_s, t_cut_end_s, how)."""
    t, s = df.t.to_numpy(), df.compressor_on.to_numpy()
    pw = df.power_ok.to_numpy()
    has_power = df.power_ok.notna().any() and bool((df.power_ok == 0).any())
    if start_h is not None:
        t_c, how = start_h * 3600.0, "given"
    elif has_power:
        t_c, how = float(t[np.flatnonzero(pw == 0)[0]]), "power_ok column"
    else:
        t_c, how = _auto_cut(df)
    after = t >= t_c
    t_end = t[-1]
    if has_power:
        z = np.flatnonzero(after & (pw == 0))
        if len(z):
            back = np.flatnonzero((np.arange(len(t)) > z[0]) & (pw == 1))
            t_end = t[back[0]] if len(back) else t[-1]
    else:
        off = np.flatnonzero(after & (s == 0))
        if len(off):
            back = np.flatnonzero((np.arange(len(t)) > off[0]) & (s == 1))
            t_end = t[back[0]] if len(back) else t[-1]
    return float(t_c), float(t_end), how


# =============== tau from past data ===============
def _tau_integral(x, T, To):
    """tau from dT/dt = (To - T)/tau, integral form: T(t) - T(t0) = (1/tau) * int (To - T) dt.
    Linear regression with intercept; unlike log(To - T) it stays unbiased when T_out varies with time.
    Returns (tau, standard error of tau) or None."""
    I = np.r_[0.0, np.cumsum(0.5 * (np.diff(x)) * ((To - T)[1:] + (To - T)[:-1]))]
    (a, b), cov = np.polyfit(I, T, 1, cov=True)
    if a <= 0:
        return None
    return 1.0 / a, float(np.sqrt(cov[0, 0])) / a ** 2


def tau_from_cycles(df, cfg, t_stop):
    """Median of tau over the OFF phases of complete normal cycles ending before t_stop."""
    t, T, s, To, g = (df[c].to_numpy() for c in ("t", "T_room", "compressor_on", "T_out", "seg"))
    e = _runs(s)
    taus = []
    for i in range(1, len(e) - 2):
        a, b = e[i], e[i + 1]
        if s[a] != 0 or t[b] > t_stop:
            continue
        idx = np.arange(a, b)
        idx = idx[t[idx] >= t[a] + cfg.tau_skip_s]
        if len(idx) < 30 or t[idx[-1]] - t[idx[0]] < cfg.tau_min_len_s or len(set(g[idx])) > 1:
            continue
        if np.any(T[idx] > To[idx] - 1):
            continue
        r = _tau_integral(t[idx] - t[idx[0]], T[idx], To[idx])
        if r is not None:
            taus.append(r[0])
    if len(taus) < cfg.tau_min_phases:
        return None
    taus = np.array(taus)
    med = float(np.median(taus))
    se = 1.2533 * 1.4826 * float(np.median(np.abs(taus - med))) / np.sqrt(len(taus))
    return dict(tau=med, se=max(se, 0.005 * med), n=len(taus), source="cycles")


def tau_from_cut(df, cfg, t_c, t_end):
    """tau from the warming curve of a past cut WITHOUT PCM (only the part relevant for T_lim)."""
    m = ((df.t >= t_c + cfg.tau_skip_s) & (df.t < t_end) & (df.compressor_on == 0) &
         (df.T_room <= cfg.t_lim + 2) & (df.T_room < df.T_out - 1)).to_numpy()
    if m.sum() < 30:
        return None
    x = df.t.to_numpy()[m]
    r = _tau_integral(x - x[0], df.T_room.to_numpy()[m], df.T_out.to_numpy()[m])
    if r is None:
        return None
    return dict(tau=r[0], se=r[1], n=int(m.sum()), source="cut")


def estimate_tau(hdf, cfg, h_stop=None, allow_cut=True):
    """Combine the two estimates. h_stop: ignore data after this time (use when the file contains the cut itself)."""
    hc = None
    if allow_cut:
        try:
            tc, te, _ = find_cut(hdf, cfg)
            hc = (tc, te)
        except ValueError:
            pass
    stop = h_stop if h_stop is not None else (hc[0] if hc else np.inf)
    cyc = tau_from_cycles(hdf, cfg, stop)
    cut = tau_from_cut(hdf, cfg, *hc) if hc else None
    if cyc is None and cut is None:
        raise ValueError(f"cannot estimate tau: fewer than {cfg.tau_min_phases} usable OFF phases and no past cut")
    pick = {"cycles": cyc, "cut": cut}.get(cfg.tau_source) or cut or cyc
    pick = dict(pick, tau_cycles=cyc["tau"] if cyc else np.nan, tau_cut=cut["tau"] if cut else np.nan)
    if cyc and cut and abs(cyc["tau"] / cut["tau"] - 1) > 0.15:
        warnings.warn(f"tau from cycles ({cyc['tau'] / 3600:.2f} h) and from the past cut ({cut['tau'] / 3600:.2f} h) "
                      "differ by more than 15 %: check the history recording")
    return pick


# =============== safe-time methods ===============
def window_data(df, t_c, t_end, cfg):
    W = min(cfg.window_min * 60.0, t_end - t_c)
    m = ((df.t >= t_c) & (df.t < t_c + W)).to_numpy()
    if m.sum() < 5:
        raise ValueError("fewer than 5 samples in the first minutes of the cut")
    if df.seg.to_numpy()[m].max() != df.seg.to_numpy()[m].min():
        raise ValueError("logging gap inside the measurement window of the cut")
    return df.t.to_numpy()[m] - t_c, df.T_room.to_numpy()[m], W


def method1(x, y, cfg):
    slope, T0 = np.polyfit(x, y, 1)
    t = 0.0 if T0 >= cfg.t_lim else (np.inf if slope <= 0 else (cfg.t_lim - T0) / slope)
    return t, float(T0), float(slope)


def forward_time(T0, tau, T_out, cfg, m_ice, hp):
    """Seconds until the room reaches T_lim. Room (C, UA=C/tau) + ice/water (hp = conductance room-PCM)."""
    if T0 >= cfg.t_lim:
        return 0.0
    if T_out <= cfg.t_lim:
        return np.inf
    if m_ice <= 0 or hp <= 0:
        return float(tau * np.log((T_out - T0) / (T_out - cfg.t_lim)))
    UA, dt = cfg.C / tau, cfg.sim_dt
    Qm, mcw = m_ice * cfg.lf, m_ice * cfg.c_water
    T, Tp, frac, t = T0, cfg.t_melt, 0.0, 0.0
    while t < cfg.max_sim_h * 3600:
        q = max(hp * (T - Tp), 0.0)
        if frac < 1.0:
            frac += q * dt / Qm                       # melting: PCM stays at T_melt
        else:
            Tp += q * dt / mcw                        # melted: the water warms up
        Tn = T + (UA * (T_out - T) - q) * dt / cfg.C
        if Tn >= cfg.t_lim:
            return t + dt * (cfg.t_lim - T) / (Tn - T)
        T, t = Tn, t + dt
    return np.inf


def fit_hp(x, y, tau, T_out, cfg, m_ice):
    """Identify hp (W/K) and T0 by least squares of the model T = Tinf - (Tinf - T0) exp(-t/tau1) on the window
    (ice still frozen/melting, PCM at T_melt): tau1 = C/(UA+hp), Tinf = (UA*T_out + hp*T_melt)/(UA+hp)."""
    UA = cfg.C / tau

    def sse(hp):
        tau1, Tinf = cfg.C / (UA + hp), (UA * T_out + hp * cfg.t_melt) / (UA + hp)
        e = np.exp(-x / tau1)
        T0 = np.sum(e * (y - Tinf * (1 - e))) / np.sum(e * e)
        r = y - (Tinf * (1 - e) + T0 * e)
        return float(np.sum(r * r)), float(T0)

    hp_max = max(6 * cfg.ua_pcm_kg * m_ice, 20.0)
    grid = np.linspace(0, hp_max, 241)
    best = grid[int(np.argmin([sse(h)[0] for h in grid]))]
    step = grid[1] - grid[0]
    fine = np.linspace(max(best - step, 0.0), best + step, 81)
    hp = float(fine[int(np.argmin([sse(h)[0] for h in fine]))])
    return hp, sse(hp)[1]


def measured_safe_time(df, t_c, t_end, t_lim):
    """Seconds after t_c of the first crossing of t_lim (3-min median filter); None if never (censored)."""
    seg = df[(df.t >= t_c) & (df.t < t_end)]
    if len(seg) < 5:
        return None
    sm = seg.set_index(pd.to_timedelta(seg.t, unit="s")).T_room.rolling("180s", center=True).median()
    hit = np.flatnonzero((sm > t_lim).to_numpy())
    return None if len(hit) == 0 else float(seg.t.to_numpy()[hit[0]] - t_c)


def _mn(v):
    return np.nan if v is None else v / 60.0


def evaluate(df, t_c, t_end, m_ice, tau_info, cfg, truth_min=None):
    """All estimates (minutes) for one cut. truth_min: optional noise-free reference (simulator)."""
    x, y, W = window_data(df, t_c, t_end, cfg)
    near = ((df.t >= t_c - 600) & (df.t <= t_c + W)).to_numpy()
    T_out = float(np.median(df.T_out.to_numpy()[near]))
    tau, se = tau_info["tau"], tau_info["se"]
    t1, T0, slope = method1(x, y, cfg)
    hp_assumed = cfg.ua_pcm_kg * m_ice
    t2 = forward_time(T0, tau, T_out, cfg, m_ice, hp_assumed)
    corners = [forward_time(T0, tau * (1 + k * 2 * se / tau), T_out, cfg, m_ice, hp_assumed * (1 + u * cfg.ua_pcm_unc))
               for k in (-1, 1) for u in ((-1, 1) if m_ice > 0 else (0,))]
    if m_ice > 0:
        hp_hat, T0_fit = fit_hp(x, y, tau, T_out, cfg, m_ice)
    else:
        hp_hat, T0_fit = 0.0, T0
    t3 = forward_time(T0_fit, tau, T_out, cfg, m_ice, hp_hat)
    ref = measured_safe_time(df, t_c, t_end, cfg.t_lim)
    est = {"M1": _mn(t1), "M2": _mn(t2), "M3": _mn(t3)}
    est["Mc"] = np.nanmin([est["M2"], est["M3"]])
    row = dict(pcm_kg=m_ice, T0_C=round(T0, 2), T_out_C=round(T_out, 1), rate_C_per_h=round(slope * 3600, 3),
               tau_h=round(tau / 3600, 2), tau_se_pct=round(100 * se / tau, 1), tau_source=tau_info["source"],
               reference_min=_mn(ref), reference_censored=ref is None,
               M1_min=est["M1"], M2_min=est["M2"], M2_lo_min=_mn(min(corners)), M2_hi_min=_mn(max(corners)),
               M3_min=est["M3"], hp_hat_W_per_K=round(hp_hat, 2),
               ua_pcm_hat_per_kg=round(hp_hat / m_ice, 2) if m_ice > 0 else np.nan, Mc_min=est["Mc"])
    if truth_min is not None:
        row["truth_min"] = truth_min
    r = truth_min if truth_min is not None else row["reference_min"]
    for k in ("M1", "M2", "M3", "Mc"):
        row[f"{k}_err_min"] = est[k] - r
    return row


# =============== simulator (room + ice), used for the demo, the sweep and the self-test ===============
SIM_C, SIM_UA, SIM_QC = 400e3, 15.0, 800.0      # J/K, W/K, W (compressor cooling power)
SIM_CASES = {"no PCM": 0.0, "3 kg ice": 3.0, "6 kg ice": 6.0}


def simulate(hours, cut_start_h=None, cut_dur_h=0.0, m_ice=0.0, seed=0, ua_pcm_kg=20.0 / 3, t_out0=25.0,
             t_lim=8.0, dt=10.0):
    """Thermostat 3.5-4.5 degC, T_out with a daily swing, optional power cut, optional ice (melts during the cut).
    Returns the CSV-format DataFrame and the noise-free safe time (minutes, NaN if never reached)."""
    rng = np.random.default_rng(seed)
    n = int(hours * 3600 / dt)
    noise = rng.normal(0, 0.05, n)
    T, on, since, Tp, frac = 4.0, 0, -1e9, 0.0, 0.0
    hp, Qm, mcw = ua_pcm_kg * m_ice, m_ice * 334e3, max(m_ice * 4.18e3, 1.0)
    c0 = None if cut_start_h is None else cut_start_h * 3600
    rows, truth = [], np.nan
    for k in range(n):
        ts = k * dt
        To = t_out0 + 1.0 * np.sin(2 * np.pi * ts / 86400)
        cut = c0 is not None and c0 <= ts < c0 + cut_dur_h * 3600
        if cut:
            on = 0
        elif on == 0 and T > 4.5 and ts - since >= 180:
            on, since = 1, ts
        elif on == 1 and T < 3.5 and ts - since >= 180:
            on, since = 0, ts
        q = 0.0
        if cut and m_ice > 0:
            q = max(hp * (T - Tp), 0.0)
            if frac < 1:
                frac += q * dt / Qm
            else:
                Tp += q * dt / mcw
        elif not cut:
            Tp, frac = 0.0, 0.0                    # ice refrozen by the compressor while the power is on
        T += (SIM_UA * (To - T) - SIM_QC * on - q) / SIM_C * dt
        if cut and np.isnan(truth) and T > t_lim:
            truth = (ts - c0) / 60
        rows.append((ts, T + noise[k], To, on, 0.0 if cut else (4.0 * on + 0.02), 0 if cut else 1, T))
    df = pd.DataFrame(rows, columns=["t_s", "T_room", "T_out", "compressor_on", "current_A", "power_ok", "T_room_true"])
    return df, truth


def make_demo(folder, cfg, ua_scale=1.0):
    os.makedirs(folder, exist_ok=True)
    hist, _ = simulate(24, cut_start_h=12, cut_dur_h=5, m_ice=0, seed=11)       # no PCM, with a PAST cut
    hp = f"{folder}/history_no_pcm.csv"
    hist.to_csv(hp, index=False)
    cases, truth = [], {}
    for i, (name, m) in enumerate(SIM_CASES.items()):
        df, tr = simulate(30, cut_start_h=14, cut_dur_h=14, m_ice=m, seed=21 + i, ua_pcm_kg=cfg.ua_pcm_kg * ua_scale)
        p = f"{folder}/cut_{name.replace(' ', '_')}.csv"
        df.drop(columns=["T_room_true"]).to_csv(p, index=False)
        cases.append(dict(name=name, path=p, start=14.0, pcm=m))
        truth[name] = tr
    return cases, truth, hp


# =============== cases, sweep, statistics ===============
def parse_cut(s):
    d = {}
    for part in s.split(","):
        k, v = part.split("=", 1)
        d[k.strip()] = v.strip()
    if "name" not in d or "path" not in d:
        raise ValueError("--cut needs at least name=...,path=...")
    for k in ("start", "pcm"):
        if k in d:
            d[k] = float(d[k])
    return d


def analyse_case(case, cfg, default_history, cache, truth=None):
    df = load_csv(case["path"], cfg)
    t_c, t_end, how = find_cut(df, cfg, case.get("start"))
    m_ice = float(case.get("pcm", 0.0))
    hpath = case.get("history") or default_history
    if hpath:
        if hpath not in cache:
            hdf = load_csv(hpath, cfg)
            cache[hpath] = (hdf, estimate_tau(hdf, cfg))
        tau_info = cache[hpath][1]
    else:
        if m_ice > 0:
            warnings.warn(f"{case['name']}: PCM present and no --history without PCM: tau from this file is biased")
        tau_info = estimate_tau(df, cfg, h_stop=t_c, allow_cut=False)
    row = evaluate(df, t_c, t_end, m_ice, tau_info, cfg, truth)
    row = dict(case=case["name"], cut_start_h=round(t_c / 3600, 3), cut_found=how, cut_end_h=round(t_end / 3600, 2), **row)
    return row, (df, t_c, t_end), tau_info


def run_sweep(cfg, tau_info, offsets, ua_scale=1.0, cut_dur_h=14.0):
    rows = []
    for off in offsets:
        start_h = 12 + off / 60
        for name, m in SIM_CASES.items():
            df, tr = simulate(start_h + cut_dur_h, cut_start_h=start_h, cut_dur_h=cut_dur_h, m_ice=m,
                              seed=1000 + off + int(10 * m), ua_pcm_kg=cfg.ua_pcm_kg * ua_scale)
            df = df.drop(columns=["T_room_true"])
            df = load_csv_df(df, cfg)
            t_c, t_end, _ = find_cut(df, cfg, start_h)
            rows.append(dict(case=name, offset_min=off, **evaluate(df, t_c, t_end, m, tau_info, cfg, tr)))
    return pd.DataFrame(rows)


def load_csv_df(df, cfg):
    with tempfile.TemporaryDirectory() as d:          # portable (no hard-coded /tmp, which does not exist on Windows)
        p = os.path.join(d, "_step5_tmp.csv")
        df.to_csv(p, index=False)
        return load_csv(p, cfg)


METHODS = ["M1", "M2", "M3", "Mc"]


def sweep_stats(sw, cfg):
    valid = sw[sw.truth_min >= cfg.window_min]                  # limit not reached during the window
    out = []
    for name in SIM_CASES:
        v = valid[valid.case == name]
        row = dict(case=name, n_valid=len(v), n_total=int((sw.case == name).sum()))
        for k in METHODS:
            e = (v[f"{k}_min"] - v.truth_min).replace([np.inf, -np.inf], np.nan)
            row.update({f"{k}_MAE": e.abs().mean(), f"{k}_bias": e.mean(), f"{k}_P90": e.abs().quantile(0.9),
                        f"{k}_worst_optimistic": max(e.max(), 0.0) if e.notna().any() else np.nan})
        out.append(row)
    return pd.DataFrame(out).set_index("case")


# =============== reporting ===============
def report_and_plot(res, data, sw, stats, cfg, out, plot=True):
    pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)
    show = ["pcm_kg", "T0_C", "tau_h", "reference_min", "M1_min", "M2_min", "M2_lo_min", "M2_hi_min", "M3_min", "Mc_min"]
    print(f"=== A) Safe time to {cfg.t_lim:g} degC after the cut starts (minutes) ===")
    print(res[show].round(1))
    err = ["M1_err_min", "M2_err_min", "M3_err_min", "Mc_err_min"]
    print("\nError = estimate - reference (positive = optimistic = unsafe side):")
    print(res[err + ["reference_censored"]].round(1))
    if (res.pcm_kg > 0).any():
        print("\nIdentified PCM conductance (M3) vs the value assumed by M2 "
              f"({cfg.ua_pcm_kg:.2f} W/K/kg):")
        print(res.loc[res.pcm_kg > 0, ["hp_hat_W_per_K", "ua_pcm_hat_per_kg"]])
    if sw is not None:
        print(f"\n=== B) Sweep: {sw.offset_min.nunique()} cut start times x {len(SIM_CASES)} cases "
              f"(only cuts with true safe time >= {cfg.window_min:g} min) ===")
        cols = [f"{k}_{s}" for k in METHODS for s in ("MAE", "bias", "worst_optimistic")]
        print(stats[["n_valid", "n_total"] + cols].round(1).to_string())
    if not plot:
        return
    try:
        import matplotlib
        import matplotlib.pyplot as plt
        n = len(data)
        fig, axes = plt.subplots(n, 1, figsize=(9, 4.0 * n), squeeze=False)
        for ax, (name, (df, t_c, t_end)) in zip(axes[:, 0], data.items()):
            r = res.loc[name]
            seg = df[(df.t >= t_c - 1800) & (df.t < t_end)]
            ax.plot((seg.t - t_c) / 60, seg.T_room, lw=0.8, label="measured T_room")
            ax.axhline(cfg.t_lim, c="k", ls=":", lw=0.8)
            for val, col, lab in [(r.reference_min, "k", "reference"), (r.M1_min, "tab:orange", "M1 linear"),
                                  (r.M2_min, "tab:green", "M2 model"), (r.M3_min, "tab:red", "M3 identified hp")]:
                if np.isfinite(val):
                    ax.axvline(val, c=col, ls="-" if col == "k" else "--", label=f"{lab}: {val:.0f} min")
            ax.axvspan(r.M2_lo_min, r.M2_hi_min, color="tab:green", alpha=0.12)
            ax.set(title=name, xlabel="minutes after the cut starts", ylabel="T [degC]")
            ax.legend(fontsize=8, loc="upper left")
        plt.tight_layout(h_pad=3.5); plt.savefig(f"{out}/safe_time_cases.png", dpi=130); plt.close(fig)
        if sw is not None:
            fig, axs = plt.subplots(1, len(SIM_CASES), figsize=(14, 4.5))
            valid = sw[sw.truth_min >= cfg.window_min]
            for ax, name in zip(axs, SIM_CASES):
                v = valid[valid.case == name]
                lim = max(v.truth_min.max(), 1) * 1.1
                ax.plot([0, lim], [0, lim], "k--", lw=0.8, label="perfect")
                for k, mk in zip(METHODS, "osv^"):
                    ax.plot(v.truth_min, v[f"{k}_min"], mk, ms=4, label=k)
                ax.set(xlabel="true safe time (min)", ylabel="estimated (min)", title=name, xlim=(0, lim), ylim=(0, lim))
                ax.legend(fontsize=7)
            plt.tight_layout(); plt.savefig(f"{out}/safe_time_sweep.png", dpi=130)
            if matplotlib.get_backend().lower() != "agg":
                plt.show()
            plt.close(fig)
        print(f"\nFigures saved in {out}")
    except Exception as e:
        print("plot skipped:", e)


def run(cases, history, cfg, out, truth=None, sweep=False, sim_ua_scale=1.0, plot=True):
    os.makedirs(out, exist_ok=True)
    cache, rows, data, tau_info = {}, [], {}, None
    for c in cases:
        row, d, tau_info = analyse_case(c, cfg, history, cache, (truth or {}).get(c["name"]))
        rows.append(row); data[c["name"]] = d
    res = pd.DataFrame(rows).set_index("case")
    res.to_csv(f"{out}/safe_time_results.csv")
    ti = tau_info
    print(f"tau = {ti['tau'] / 3600:.2f} h +- {100 * ti['se'] / ti['tau']:.1f} % ({ti['source']}, n={ti['n']}); "
          f"cycles: {ti['tau_cycles'] / 3600:.2f} h, past cut: {ti['tau_cut'] / 3600:.2f} h  "
          f"[assumed C = {cfg.C / 1e3:.0f} kJ/K]\n")
    sw = stats = None
    if sweep:
        sw = run_sweep(cfg, ti, range(0, 80, 5), sim_ua_scale)
        sw.to_csv(f"{out}/safe_time_sweep.csv", index=False, float_format="%.3f")
        stats = sweep_stats(sw, cfg)
        stats.to_csv(f"{out}/safe_time_sweep_summary.csv")
    report_and_plot(res, data, sw, stats, cfg, out, plot)
    print(f"Results saved in: {os.path.abspath(out)}")
    return dict(results=res, sweep=sw, stats=stats, tau=ti)


# =============== self-test ===============
def selftest(out):
    cfg, ok = Config(), True

    def check(cond, msg):
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + msg)
        ok &= bool(cond)

    true_tau = SIM_C / SIM_UA
    cases, truth, hist = make_demo(f"{out}/input", cfg)
    r = run(cases, hist, cfg, f"{out}/demo", truth, sweep=True, plot=False)
    ti, res, st = r["tau"], r["results"], r["stats"]
    check(abs(ti["tau_cycles"] / true_tau - 1) < 0.10, f"tau from cycles within 10 % of truth ({ti['tau_cycles'] / 3600:.2f} h)")
    check(abs(ti["tau_cut"] / true_tau - 1) < 0.05, f"tau from a past cut within 5 % of truth ({ti['tau_cut'] / 3600:.2f} h)")
    check(abs(res.loc["no PCM", "M2_err_min"]) < 5, f"no PCM: M2 error {res.loc['no PCM', 'M2_err_min']:.1f} min (< 5)")
    for n in ("3 kg ice", "6 kg ice"):
        check(abs(res.loc[n, "M3_err_min"]) < 0.10 * res.loc[n, "truth_min"],
              f"{n}: M3 within 10 % of the truth ({res.loc[n, 'M3_err_min']:.1f} min)")
        check(st.loc[n, "M1_bias"] < 0, f"{n}: M1 is on the conservative side on average over the sweep "
              f"(bias {st.loc[n, 'M1_bias']:.0f} min)")
    check(st[[f"{k}_MAE" for k in ("M2", "M3")]].notna().all().all(), "sweep statistics computed")

    # M2 uses an ASSUMED UA_pcm; if the real ice coupling is 30 % lower, M3 (identified) must do better
    cases2, truth2, hist2 = make_demo(f"{out}/input_mis", cfg, ua_scale=0.7)
    r2 = run(cases2, hist2, cfg, f"{out}/mis", truth2, sweep=True, sim_ua_scale=0.7, plot=False)
    s2 = r2["stats"].loc[["3 kg ice", "6 kg ice"]]
    check(s2.M3_MAE.mean() < s2.M2_MAE.mean(), f"UA_pcm 30 % off: M3 sweep MAE {s2.M3_MAE.round(1).tolist()} "
          f"< M2 {s2.M2_MAE.round(1).tolist()} (mean over the ice cases)")
    check(s2.M3_worst_optimistic.max() < s2.M2_worst_optimistic.max(),
          f"UA_pcm 30 % off: M3 worst unsafe-side error {s2.M3_worst_optimistic.round(1).tolist()} "
          f"< M2 {s2.M2_worst_optimistic.round(1).tolist()}")

    # automatic cut detection: no start, no power_ok column
    d = pd.read_csv(cases[0]["path"]).drop(columns=["power_ok"])
    p = f"{out}/input/auto.csv"; d.to_csv(p, index=False)
    t_c, _, how = find_cut(load_csv(p, cfg), cfg)
    check(14 * 3600 <= t_c <= 14 * 3600 + 3000, f"automatic cut start {t_c / 3600:.2f} h within 50 min after the real 14 h ({how})")

    # alias columns + minutes as time unit
    d = pd.read_csv(cases[1]["path"])
    d = d.rename(columns={"t_s": "time_min", "T_room": "T_air", "compressor_on": "state"})
    d["time_min"] /= 60
    p = f"{out}/input/alias.csv"; d.to_csv(p, index=False)
    r3 = run([dict(name="alias", path=p, start=14.0, pcm=3.0)], hist, cfg, f"{out}/alias", plot=False)
    check(abs(r3["results"].loc["alias", "M3_err_min"]) < 0.10 * truth["3 kg ice"], "aliases and minutes as time unit are read correctly")

    # a cut that ends before the limit is reached -> censored reference, no crash
    d = pd.read_csv(cases[0]["path"]); p = f"{out}/input/short.csv"
    d[d.t_s < 15.2 * 3600].to_csv(p, index=False)
    r4 = run([dict(name="short", path=p, start=14.0, pcm=0.0)], hist, cfg, f"{out}/short", plot=False)
    check(bool(r4["results"].loc["short", "reference_censored"]), "cut shorter than the safe time: reference reported as censored")
    print("\nSELFTEST " + ("PASSED" if ok else "FAILED"))
    return ok


# =============== command line ===============
def _apply_overrides(cfg, items):
    types = {f.name: f.type for f in fields(Config)}
    for it in items:
        k, _, v = it.partition("=")
        if k not in types:
            raise SystemExit(f"--set: unknown parameter '{k}'. Valid: {', '.join(types)}")
        cast = {"int": int, "float": float, "str": str, int: int, float: float, str: str}[types[k]]
        cfg = replace(cfg, **{k: cast(v)})
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cut", action="append", default=[], help='"name=..,path=..,start=..,pcm=..,history=.." (repeatable)')
    ap.add_argument("--history", help="recording of the room without PCM, used to learn tau")
    ap.add_argument("--t-lim", type=float); ap.add_argument("--t-out", type=float)
    ap.add_argument("--C", type=float, help="room thermal capacity, J/K")
    ap.add_argument("--ua-pcm", type=float, help="assumed PCM-room conductance per kg of ice (M2 only), W/K/kg")
    ap.add_argument("--window-min", type=float, help="first minutes of the cut used by M1 and M3")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="override any Config parameter")
    ap.add_argument("--out", default="data/step5")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--no-sweep", action="store_true", help="demo: skip the sweep over cut start times")
    ap.add_argument("--sim-ua-scale", type=float, default=1.0,
                    help="demo: true ice coupling = this x the UA_pcm assumed by M2 (shows what M3 gains)")
    ap.add_argument("--selftest", action="store_true")
    a, unknown = ap.parse_known_args(argv)
    if unknown:
        msg = f"unrecognised arguments: {unknown}"
        if "ipykernel" in sys.modules:
            print("WARNING:", msg)
        else:
            ap.error(msg)
    cfg = _apply_overrides(Config(), a.set)
    for flag, name in (("t_lim", "t_lim"), ("t_out", "t_out"), ("C", "C"), ("ua_pcm", "ua_pcm_kg"), ("window_min", "window_min")):
        if getattr(a, flag) is not None:
            cfg = replace(cfg, **{name: getattr(a, flag)})
    if a.selftest:
        sys.exit(0 if selftest(a.out) else 1)
    if a.cut and not a.demo:
        run([parse_cut(c) for c in a.cut], a.history, cfg, a.out)
    else:
        if not a.demo:
            print("No input files given: running the demo (use --help to pass your own CSVs).\n")
        cases, truth, hist = make_demo(f"{a.out}/input", cfg, a.sim_ua_scale)
        run(cases, a.history or hist, cfg, a.out, truth, sweep=not a.no_sweep, sim_ua_scale=a.sim_ua_scale)


if __name__ == "__main__":
    main()