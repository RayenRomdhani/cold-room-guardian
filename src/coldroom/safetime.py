"""Cold-room safe-time estimation after a power cut (ported from step 5) and a live forecast API.

Safe time = minutes from the start of a power cut until the room reaches ``T_lim``.

Methods
-------
M1  linear extrapolation of the warming rate measured in the first minutes of the cut.
M2  physical model with ``tau = C/UA`` learned from PAST data and an ASSUMED PCM conductance
    (``UA_pcm`` per kg of ice). Without PCM it is the closed form
    ``tau * ln((T_out - T0) / (T_out - T_lim))``; with PCM the room + ice/water system is
    integrated (melting phase, then warming water).
M3  same model, but the PCM conductance ``hp`` is IDENTIFIED from the first minutes of the cut
    (least-squares fit of the model to the window), so ``UA_pcm`` need not be known in advance.
Mc  the lower of M2 and M3, ``min(M2, M3)``. Both models assume fully frozen ice at ``T_melt``
    at the cut, so Mc can be optimistic when the ice is already partly melted (6 kg case on the
    v1 twin: 11.6 % melted at the cut, Mc +12 min); ice below ``T_melt`` makes it pessimistic.

Reference = first time the MEASURED room temperature (3-min median filter) crosses ``T_lim``.
Error = estimate - reference in minutes (positive = optimistic = unsafe side).

Inputs to state in any report: ``C`` (room thermal capacity), ``T_out`` (column or
``SafeTimeConfig.t_out``) and, for M2 only, ``UA_pcm`` per kg. M3 needs ``C`` but not ``UA_pcm``.
"""
from __future__ import annotations

import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path

import numpy as np
import pandas as pd

from coldroom.config import SafeTimeConfig
from coldroom.io import SAFETIME_ROLES, normalise

Source = str | Path | pd.DataFrame
#: ``simulator(m_ice, offset_min) -> (raw frame, cut start in hours from the first row or None
#: for detection, noise-free safe time in minutes or NaN)``.
Simulator = Callable[[float, int], tuple[pd.DataFrame, float | None, float]]

METHODS = ["M1", "M2", "M3", "Mc"]
FORECAST_KEYS = ("M1_min", "M2_min", "M2_lo_min", "M2_hi_min", "M3_min", "Mc_min", "T0_C",
                 "hp_hat_W_per_K")
#: Minimum number of samples in the measurement window of a cut.
MIN_WINDOW_SAMPLES = 5
_COLUMNS = ["t", "T_room", "T_out", "compressor_on", "power_ok", "seg"]


# =============== loading ===============
def load(src: Source, cfg: SafeTimeConfig) -> pd.DataFrame:
    """Normalised frame (t, T_room, T_out, compressor_on, power_ok, seg), read in memory.

    Args:
        src: CSV path or raw frame (common format, legacy step-5 format or any alias).
        cfg: safe-time settings (``min_run_s``, ``gap_factor``, ``t_out`` when there is no column).

    Raises:
        ValueError: the data cannot be used (message names the file when ``src`` is a path).
    """
    try:
        raw = src if isinstance(src, pd.DataFrame) else pd.read_csv(src)
        d = normalise(raw, SAFETIME_ROLES, min_rows=20, min_run_s=cfg.min_run_s,
                      gap_factor=cfg.gap_factor, t_out_default=cfg.t_out)
    except ValueError as e:
        raise ValueError(f"{src if not isinstance(src, pd.DataFrame) else 'frame'}: {e}") from e
    attrs = dict(d.attrs)
    d = d[_COLUMNS]
    d.attrs.update(attrs)
    return d


# =============== cut start / end ===============
def _runs(s: np.ndarray) -> np.ndarray:
    """Indices where a run of equal states starts, plus the length (run edges)."""
    return np.r_[0, np.flatnonzero(np.diff(s)) + 1, len(s)]


def _auto_cut(df: pd.DataFrame) -> tuple[float, str]:
    """Start of the first OFF run much longer than the typical one.

    The cut is dated at the moment the compressor SHOULD have restarted (room reaches the usual
    restart temperature), i.e. a worst-case thermostat phase.
    """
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
    starts = [i for i in e[1:-1] if s[i] == 1 and i < a]
    if len(starts) < 3:
        return float(t[a]), "automatic (start of the long OFF run; too few cycles before it for a better estimate)"
    t_on_level = float(np.median(T[starts]))
    hit = np.flatnonzero(T[a:b + 1] > t_on_level)
    if len(hit):
        return float(t[a + hit[0]]), "automatic (moment the compressor should have restarted)"
    return float(t[a]), "automatic (start of the long OFF run)"


def find_cut(df: pd.DataFrame, cfg: SafeTimeConfig, start_h: float | None = None) -> tuple[float, float, str]:
    """``(t_cut_start_s, t_cut_end_s, how)``.

    The start is ``start_h`` if given, else the first ``power_ok == 0`` row, else automatic
    detection. The end is the return of the power (or of the compressor), else the last row.
    """
    if start_h is not None:
        t_c, how = start_h * 3600.0, "given"
    elif _has_power(df):
        t_c, how = float(df.t.to_numpy()[np.flatnonzero(df.power_ok.to_numpy() == 0)[0]]), "power_ok column"
    else:
        t_c, how = _auto_cut(df)
    t_end, _ = _cut_end(df, t_c)
    return float(t_c), t_end, how


def _has_power(df: pd.DataFrame) -> bool:
    """True when ``power_ok`` is recorded and shows at least one outage row."""
    return bool(df.power_ok.notna().any() and (df.power_ok == 0).any())


def _cut_end(df: pd.DataFrame, t_c: float) -> tuple[float, bool]:
    """``(end of the cut starting at t_c, restored)``.

    The end is the first row with ``power_ok == 1`` after the first outage row at or after
    ``t_c``; without a ``power_ok`` outage it is the first ``compressor_on == 1`` row after the
    first OFF row. ``restored`` is False (end = last row) when that return is not in the data.
    """
    t = df.t.to_numpy()
    v = df["power_ok" if _has_power(df) else "compressor_on"].to_numpy()
    first = np.flatnonzero((t >= t_c) & (v == 0))
    if len(first):
        back = np.flatnonzero((np.arange(len(t)) > first[0]) & (v == 1))
        if len(back):
            return float(t[back[0]]), True
    return float(t[-1]), False


# =============== tau from past data ===============
def _tau_integral(x: np.ndarray, T: np.ndarray, To: np.ndarray) -> tuple[float, float] | None:
    """tau from ``dT/dt = (To - T)/tau`` in integral form, ``T - T(0) = (1/tau) int (To - T) dt``.

    Linear regression with intercept; unlike ``log(To - T)`` it stays unbiased when ``T_out``
    varies with time. Returns ``(tau, standard error of tau)`` or None.
    """
    integral = np.r_[0.0, np.cumsum(0.5 * (np.diff(x)) * ((To - T)[1:] + (To - T)[:-1]))]
    (a, _), cov = np.polyfit(integral, T, 1, cov=True)
    if a <= 0:
        return None
    return 1.0 / a, float(np.sqrt(cov[0, 0])) / a ** 2


def tau_from_cycles(df: pd.DataFrame, cfg: SafeTimeConfig, t_stop: float) -> dict | None:
    """Median of tau over the OFF phases of complete normal cycles ending before ``t_stop``.

    ``se`` is the robust standard error of that median from the spread of the per-cycle
    estimates: ``1.2533 * 1.4826 * MAD / sqrt(n)``, floored at 0.5 % of tau (legacy values).
    """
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
    arr = np.array(taus)
    med = float(np.median(arr))
    se = 1.2533 * 1.4826 * float(np.median(np.abs(arr - med))) / np.sqrt(len(arr))
    return dict(tau=med, se=max(se, 0.005 * med), n=len(arr), source="cycles")


def tau_from_cut(df: pd.DataFrame, cfg: SafeTimeConfig, t_c: float, t_end: float) -> dict | None:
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


def estimate_tau(hdf: pd.DataFrame, cfg: SafeTimeConfig, h_stop: float | None = None,
                 allow_cut: bool = True) -> dict:
    """Combine the cycle and past-cut estimates of tau (keys tau, se, n, source, tau_cycles, tau_cut).

    Args:
        hdf: normalised history recording of the room WITHOUT PCM.
        cfg: safe-time settings (``tau_source`` picks auto | cycles | cut).
        h_stop: ignore data after this time (use when the file contains the cut itself).
        allow_cut: also look for a past power cut in ``hdf``.

    Raises:
        ValueError: neither enough OFF phases nor a past cut.
    """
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
def window_data(df: pd.DataFrame, t_c: float, t_end: float, cfg: SafeTimeConfig) -> tuple[np.ndarray, np.ndarray, float]:
    """``(seconds after the cut, T_room, window length)`` over the first ``window_min`` of the cut.

    Raises:
        ValueError: fewer than 5 samples, or a logging gap inside the window.
    """
    W = min(cfg.window_min * 60.0, t_end - t_c)
    m = ((df.t >= t_c) & (df.t < t_c + W)).to_numpy()
    if m.sum() < MIN_WINDOW_SAMPLES:
        raise ValueError(f"fewer than {MIN_WINDOW_SAMPLES} samples in the first minutes of the cut")
    if df.seg.to_numpy()[m].max() != df.seg.to_numpy()[m].min():
        raise ValueError("logging gap inside the measurement window of the cut")
    return df.t.to_numpy()[m] - t_c, df.T_room.to_numpy()[m], W


def method1(x: np.ndarray, y: np.ndarray, cfg: SafeTimeConfig) -> tuple[float, float, float]:
    """M1: ``(seconds to T_lim, T0, slope in degC/s)`` from a straight-line fit of the window."""
    slope, T0 = np.polyfit(x, y, 1)
    t = 0.0 if T0 >= cfg.t_lim else (np.inf if slope <= 0 else (cfg.t_lim - T0) / slope)
    return t, float(T0), float(slope)


def room_steps(T0: float, tau: float, T_out: float, cfg: SafeTimeConfig, m_ice: float,
               hp: float, product: tuple[float, float, float] | None = None
               ) -> Iterator[tuple[float, float, float]]:
    """Trajectory of the M2/M3 model: ``(t s, T_room, T_product)`` every ``sim_dt`` from t = 0.

    Room (C, UA = C/tau) + ice/water (hp = room-PCM conductance, ice fully frozen at ``t_melt``
    at t = 0). Without ice (``m_ice <= 0`` or ``hp <= 0``) it is the plain first-order warming.
    ``product = (C_prod, h_ap, P0)`` adds a product node coupled to the room air by ``h_ap``
    (two-node room; ``cfg.C`` is then the air capacity); without it ``T_product`` is NaN.
    Stops after ``max_sim_h``.
    """
    UA, dt = cfg.C / tau, cfg.sim_dt
    ice = m_ice > 0 and hp > 0
    Qm, mcw = m_ice * cfg.lf, m_ice * cfg.c_water
    T, Tp, frac, t = T0, cfg.t_melt, 0.0, 0.0
    c_prod, h_ap, P = product if product is not None else (np.inf, 0.0, np.nan)
    yield t, T, P
    while t < cfg.max_sim_h * 3600:
        q = 0.0
        if ice:
            q = max(hp * (T - Tp), 0.0)
            if frac < 1.0:
                frac += q * dt / Qm                   # melting: PCM stays at T_melt
            else:
                Tp += q * dt / mcw                    # melted: the water warms up
        if product is None:
            T = T + (UA * (T_out - T) - q) * dt / cfg.C
        else:
            q_ap = h_ap * (T - P)                     # air -> product
            T, P = T + (UA * (T_out - T) - q - q_ap) * dt / cfg.C, P + q_ap * dt / c_prod
        t = t + dt
        yield t, T, P


def first_crossing(steps: Iterable[tuple[float, ...]], t_lim: float, k: int = 1) -> float:
    """Seconds at which item ``k`` of a ``(t, ...)`` trajectory first reaches ``t_lim``
    (linear inside the step), else inf."""
    it = iter(steps)
    first = next(it)
    t_prev, T_prev = first[0], first[k]
    if T_prev >= t_lim:
        return 0.0
    for row in it:
        t, T = row[0], row[k]
        if T >= t_lim:
            return t_prev + (t - t_prev) * (t_lim - T_prev) / (T - T_prev)
        t_prev, T_prev = t, T
    return np.inf


def forward_time(T0: float, tau: float, T_out: float, cfg: SafeTimeConfig, m_ice: float, hp: float) -> float:
    """Seconds until the room reaches T_lim. Room (C, UA = C/tau) + ice/water (hp = room-PCM conductance)."""
    if T0 >= cfg.t_lim:
        return 0.0
    if T_out <= cfg.t_lim:
        return np.inf
    if m_ice <= 0 or hp <= 0:
        return float(tau * np.log((T_out - T0) / (T_out - cfg.t_lim)))
    return first_crossing(room_steps(T0, tau, T_out, cfg, m_ice, hp), cfg.t_lim)


def band_corners(tau: float, se: float, hp: float, m_ice: float,
                 cfg: SafeTimeConfig) -> list[tuple[float, float]]:
    """``(tau, hp)`` corners of the M2 band: ``tau +- tau_band_k se`` x ``hp (1 +- ua_pcm_unc)``.

    The hp corners are used only with ice; no corners (empty list) when ``se`` is not finite.
    """
    if not np.isfinite(se):
        return []
    return [(tau * (1 + k * cfg.tau_band_k * se / tau), hp * (1 + u * cfg.ua_pcm_unc))
            for k in (-1, 1) for u in ((-1, 1) if m_ice > 0 else (0,))]


def fit_hp(x: np.ndarray, y: np.ndarray, tau: float, T_out: float, cfg: SafeTimeConfig,
           m_ice: float) -> tuple[float, float]:
    """Identify ``(hp in W/K, T0)`` by least squares on the window.

    Model (ice still melting, PCM at T_melt): ``T = Tinf - (Tinf - T0) exp(-t/tau1)`` with
    ``tau1 = C/(UA + hp)`` and ``Tinf = (UA T_out + hp T_melt)/(UA + hp)``. Grid search over
    ``[0, max(hp_max_factor UA_pcm m_ice, hp_max_floor)]`` (``hp_grid_n`` points) followed by a
    finer grid (``hp_fine_n`` points) around the best point.
    """
    UA = cfg.C / tau

    def sse(hp: float) -> tuple[float, float]:
        tau1, Tinf = cfg.C / (UA + hp), (UA * T_out + hp * cfg.t_melt) / (UA + hp)
        e = np.exp(-x / tau1)
        T0 = np.sum(e * (y - Tinf * (1 - e))) / np.sum(e * e)
        r = y - (Tinf * (1 - e) + T0 * e)
        return float(np.sum(r * r)), float(T0)

    hp_max = max(cfg.hp_max_factor * cfg.ua_pcm_kg * m_ice, cfg.hp_max_floor)
    grid = np.linspace(0, hp_max, cfg.hp_grid_n)
    best = grid[int(np.argmin([sse(h)[0] for h in grid]))]
    step = grid[1] - grid[0]
    fine = np.linspace(max(best - step, 0.0), best + step, cfg.hp_fine_n)
    hp = float(fine[int(np.argmin([sse(h)[0] for h in fine]))])
    return hp, sse(hp)[1]


def measured_safe_time(df: pd.DataFrame, t_c: float, t_end: float, t_lim: float) -> float | None:
    """Seconds after t_c of the first crossing of t_lim (3-min median filter); None if never (censored)."""
    seg = df[(df.t >= t_c) & (df.t < t_end)]
    if len(seg) < 5:
        return None
    sm = seg.set_index(pd.to_timedelta(seg.t, unit="s")).T_room.rolling("180s", center=True).median()
    hit = np.flatnonzero((sm > t_lim).to_numpy())
    return None if len(hit) == 0 else float(seg.t.to_numpy()[hit[0]] - t_c)


def true_safe_time(raw: pd.DataFrame, t_lim: float, col: str = "T_room_true") -> float:
    """Noise-free minutes from the cut (first ``mains_ok == 0``) until ``col`` reaches t_lim.

    For twin frames (columns ``t_s``, ``mains_ok`` and ``col``: ``T_room_true`` for the air,
    ``T_prod_true`` for the product of the v2 twin); NaN if there is no cut or the limit is
    never reached. Uses ``>=`` t_lim (the legacy simulator truth uses ``>``).
    """
    t = raw.t_s.to_numpy(float)
    cut = np.flatnonzero(raw.mains_ok.to_numpy() == 0)
    if not len(cut):
        return np.nan
    t_c = t[cut[0]]
    hit = np.flatnonzero((t >= t_c) & (raw[col].to_numpy() >= t_lim))
    return float((t[hit[0]] - t_c) / 60.0) if len(hit) else np.nan


def _mn(v: float | None) -> float:
    """Seconds to minutes (None -> NaN)."""
    return np.nan if v is None else v / 60.0


def _estimate(df: pd.DataFrame, t_c: float, t_end: float, m_ice: float, tau_info: Mapping,
              cfg: SafeTimeConfig) -> dict:
    """All model estimates for one cut, from the window ``[t_c, t_c + window_min)`` only."""
    x, y, W = window_data(df, t_c, t_end, cfg)
    near = ((df.t >= t_c - cfg.t_out_pre_s) & (df.t <= t_c + W)).to_numpy()
    T_out = float(np.median(df.T_out.to_numpy()[near]))
    tau, se = tau_info["tau"], float(tau_info.get("se", np.nan))
    t1, T0, slope = method1(x, y, cfg)
    hp_assumed = cfg.ua_pcm_kg * m_ice
    t2 = forward_time(T0, tau, T_out, cfg, m_ice, hp_assumed)
    corners = [forward_time(T0, tc, T_out, cfg, m_ice, hc)
               for tc, hc in band_corners(tau, se, hp_assumed, m_ice, cfg)] or [np.nan]
    if m_ice > 0:
        hp_hat, T0_fit = fit_hp(x, y, tau, T_out, cfg, m_ice)
    else:
        hp_hat, T0_fit = 0.0, T0
    t3 = forward_time(T0_fit, tau, T_out, cfg, m_ice, hp_hat)
    M2, M3 = _mn(t2), _mn(t3)
    return dict(M1_min=_mn(t1), M2_min=M2, M2_lo_min=_mn(min(corners)), M2_hi_min=_mn(max(corners)),
                M3_min=M3, Mc_min=float(np.nanmin([M2, M3])), T0_C=T0, hp_hat_W_per_K=hp_hat,
                T_out_C=T_out, slope_C_per_s=slope)


def forecast(df: pd.DataFrame, t_cut_s: float, m_ice: float, tau_info: Mapping | None,
             cfg: SafeTimeConfig) -> dict:
    """Live safe-time forecast (minutes after the cut) from data up to "now". Never raises on data shortage.

    The measurement window is ``[t_cut_s, t_cut_s + window_min)``, cut short at the return of the
    power (first ``power_ok == 1`` row after the cut, else first ``compressor_on == 1`` row; same
    rule as :func:`find_cut`), so post-restoration cooling never enters M1, T0 or the hp fit.
    ``T_out`` is the median over the window and the ``t_out_pre_s`` before the cut. Later data do
    not change the result; if fewer than ``window_min`` minutes have elapsed, the window is
    whatever is available. No measured reference is needed.

    Mc is the lower of M2 and M3. Both assume fully frozen ice at ``T_melt`` at the cut, so Mc can
    be optimistic when the ice is already partly melted (it is not a guaranteed lower bound).

    Uncertainty band ``[M2_lo_min, M2_hi_min]``: M2 evaluated at the corners
    ``tau +- tau_band_k * se`` x ``UA_pcm (1 +- ua_pcm_unc)`` (UA_pcm corners only with PCM), where
    ``se`` is the standard error of tau from ``tau_info``: the robust standard error of the median
    over past OFF cycles (spread of the per-cycle estimates) or the regression standard error of a
    past cut, as returned by :func:`estimate_tau`. If ``se`` is missing or NaN the band is NaN and
    the other estimates are still given.

    Args:
        df: normalised frame (:func:`load`) holding data up to now.
        t_cut_s: start of the cut in seconds of ``df.t``.
        m_ice: kg of ice (PCM) in the room.
        tau_info: tau estimate (keys ``tau``, ``se`` in seconds) from :func:`estimate_tau`; None
            (or a non-finite ``tau``) when tau could not be learned.
        cfg: safe-time settings.

    Returns:
        Keys ``M1_min, M2_min, M2_lo_min, M2_hi_min, M3_min, Mc_min`` (minutes; ``inf`` when the
        limit is never reached within ``max_sim_h``), ``T0_C`` (room temperature at the cut, M1
        intercept), ``hp_hat_W_per_K`` (identified PCM conductance, 0 without PCM) and ``status``:

        - ``"ok"``: cut in progress, estimates from the window;
        - ``"power_back"``: power returned inside the window; estimates use only the rows before
          the return, and are all NaN if fewer than ``MIN_WINDOW_SAMPLES`` such rows exist;
        - ``"insufficient_data"``: fewer than ``MIN_WINDOW_SAMPLES`` rows after the cut, a logging
          gap in the window, or ``t_cut_s`` after the last row; all values NaN;
        - ``"no_tau"``: no usable tau; all values NaN.
    """
    est, status = live_estimate(df, t_cut_s, m_ice, tau_info, cfg)
    if est is None:
        return _nan_forecast(status)
    return {**{k: float(est[k]) for k in FORECAST_KEYS}, "status": status}


def live_estimate(df: pd.DataFrame, t_cut_s: float, m_ice: float, tau_info: Mapping | None,
                  cfg: SafeTimeConfig) -> tuple[dict | None, str]:
    """``(estimates, status)`` behind :func:`forecast`; estimates is None when every value is NaN.

    The estimates dict also holds ``T_out_C`` (ambient used) and ``slope_C_per_s`` (M1 rate).
    Window, cut-end handling and the statuses are those documented in :func:`forecast`.
    """
    t_end, restored = _cut_end(df, t_cut_s)
    status = "power_back" if restored and t_end < t_cut_s + cfg.window_min * 60.0 else "ok"
    if tau_info is None or not np.isfinite(tau_info.get("tau", np.nan)):
        return None, "no_tau"
    try:
        return _estimate(df, t_cut_s, t_end if restored else np.inf, m_ice, tau_info, cfg), status
    except ValueError:
        return None, "insufficient_data" if status == "ok" else status


def _nan_forecast(status: str) -> dict:
    """Forecast result with every estimate NaN."""
    return {**{k: np.nan for k in FORECAST_KEYS}, "status": status}


def evaluate(df: pd.DataFrame, t_c: float, t_end: float, m_ice: float, tau_info: Mapping,
             cfg: SafeTimeConfig, truth_min: float | None = None) -> dict:
    """All estimates (minutes) for one recorded cut, with the measured reference and the errors.

    ``truth_min`` is an optional noise-free reference (simulator); when given, errors are
    computed against it instead of the measured reference.
    """
    est = _estimate(df, t_c, t_end, m_ice, tau_info, cfg)
    tau, se, hp_hat = tau_info["tau"], tau_info["se"], est["hp_hat_W_per_K"]
    ref = measured_safe_time(df, t_c, t_end, cfg.t_lim)
    row = dict(pcm_kg=m_ice, T0_C=round(est["T0_C"], 2), T_out_C=round(est["T_out_C"], 1),
               rate_C_per_h=round(est["slope_C_per_s"] * 3600, 3), tau_h=round(tau / 3600, 2),
               tau_se_pct=round(100 * se / tau, 1), tau_source=tau_info["source"],
               reference_min=_mn(ref), reference_censored=ref is None,
               M1_min=est["M1_min"], M2_min=est["M2_min"], M2_lo_min=est["M2_lo_min"],
               M2_hi_min=est["M2_hi_min"], M3_min=est["M3_min"], hp_hat_W_per_K=round(hp_hat, 2),
               ua_pcm_hat_per_kg=round(hp_hat / m_ice, 2) if m_ice > 0 else np.nan, Mc_min=est["Mc_min"])
    if truth_min is not None:
        row["truth_min"] = truth_min
    r = truth_min if truth_min is not None else row["reference_min"]
    for k in METHODS:
        row[f"{k}_err_min"] = est[f"{k}_min"] - r
    return row


# =============== sweep, statistics ===============
def sweep(simulator: Simulator, cases: Mapping[str, float], offsets_min: Iterable[int],
          tau_info: Mapping, cfg: SafeTimeConfig) -> pd.DataFrame:
    """Evaluate every case at every cut-start offset on simulated data.

    Args:
        simulator: ``simulator(m_ice, offset_min) -> (raw, start_h, truth_min)``; ``start_h`` is
            the cut start in hours from the first row (None: from ``power_ok`` or detection).
            The legacy simulator (regression) and the twin (headline) both fit this shape.
        cases: case name -> kg of ice.
        offsets_min: cut-start offsets in minutes (passed to the simulator).
        tau_info: tau estimate from :func:`estimate_tau`.
        cfg: safe-time settings.

    Returns:
        One row per (offset, case): ``case, offset_min`` and the :func:`evaluate` columns.
    """
    rows = []
    for off in offsets_min:
        for name, m in cases.items():
            raw, start_h, truth = simulator(m, off)
            df = load(raw, cfg)
            t_c, t_end, _ = find_cut(df, cfg, start_h)
            rows.append(dict(case=name, offset_min=off, **evaluate(df, t_c, t_end, m, tau_info, cfg, truth)))
    return pd.DataFrame(rows)


def sweep_stats(sw: pd.DataFrame, cfg: SafeTimeConfig) -> pd.DataFrame:
    """Per case: MAE, bias, P90 of |error| and worst optimistic error of each method vs the truth.

    Only cuts whose true safe time is at least ``window_min`` are used (the limit must not be
    reached during the measurement window).
    """
    valid = sw[sw.truth_min >= cfg.window_min]
    out = []
    for name in sw.case.unique():
        v = valid[valid.case == name]
        row = dict(case=name, n_valid=len(v), n_total=int((sw.case == name).sum()))
        for k in METHODS:
            st = error_stats(v[f"{k}_min"] - v.truth_min)
            row.update({f"{k}_{s}": st[s] for s in ("MAE", "bias", "P90", "worst_optimistic")})
        out.append(row)
    return pd.DataFrame(out).set_index("case")


def error_stats(e: pd.Series) -> dict:
    """Statistics of estimate - truth errors in minutes (positive = optimistic = unsafe side).

    ``MAE``, ``bias``, ``P90`` (of |error|) and ``worst_optimistic`` (largest positive error, 0 if
    none) use the finite errors. An infinite estimate against a finite truth (limit never reached
    in the forward model) is an optimistic error: it counts in ``pct_optimistic`` (share of the
    non-NaN errors, in %) and in ``n_inf``. ``n`` = non-NaN errors.
    """
    e = pd.Series(e, dtype=float)
    f = e.replace([np.inf, -np.inf], np.nan)
    known = e.dropna()
    return dict(MAE=f.abs().mean(), bias=f.mean(), P90=f.abs().quantile(0.9),
                worst_optimistic=max(f.max(), 0.0) if f.notna().any() else np.nan,
                pct_optimistic=100.0 * float((known > 0).mean()) if len(known) else np.nan,
                n_inf=int(np.isposinf(known).sum()), n=len(known))
