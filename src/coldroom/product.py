"""Virtual product probe and product safe-time forecast after a power cut.

The firmware measures the AIR temperature only, while the food-safety limit (8 degC headline,
4 degC sensitivity) applies to the PRODUCT. The virtual probe estimates the product temperature
as a first-order lag of the measured air, ``dP/dt = (T_air - P) / tau_p`` with
``tau_p = C_prod / h_ap`` (:class:`coldroom.config.ProductProbeConfig`, an ASSUMPTION taken from
the v2 twin's air/product split). It is what a food-simulant probe (a DS18B20 in a glycol bottle)
would read.

The forecast integrates the air trajectory predicted by the safe-time M2 model
(:func:`coldroom.safetime.room_steps`: ``T0`` from the first minutes of the cut, tau from past
cycles, ambient from the data, assumed PCM conductance) through the same lag, starting from the
probe value at the cut. The air model uses ``UA = probe.C_air / tau`` because on a two-node room
the OFF-cycle tau is the air-node time constant. The air model ignores the heat the product
draws from the air, so the predicted air (and product) warms too fast: the estimate errs on the
safe side.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace

import numpy as np
import pandas as pd

from coldroom import safetime
from coldroom.config import LIMITS, PRODUCT_PROBE, ProductProbeConfig, SafeTimeConfig

#: Product limits forecast by default (headline first).
DEFAULT_LIMITS = (LIMITS.T_high, LIMITS.T_low)


def key(t_lim: float) -> str:
    """Result key prefix for a limit, e.g. ``prod_8C`` for 8 degC."""
    return f"prod_{t_lim:g}C"


def product_estimate(t_s: np.ndarray, T_air: np.ndarray, tau_p_s: float,
                     T0: float | None = None) -> np.ndarray:
    """Virtual product probe: first-order lag of the measured air temperature.

    Exact discretisation for a piecewise-constant air temperature over each (possibly uneven)
    step: ``P[k] = P[k-1] + (1 - exp(-dt/tau_p)) (T_air[k] - P[k-1])``.

    Args:
        t_s: sample times in seconds (increasing).
        T_air: measured air temperature at those times.
        tau_p_s: product time constant in seconds; 0 means no lag (product = air).
        T0: product temperature at the first sample; None starts at the first air sample.
    """
    t, air = np.asarray(t_s, dtype=float), np.asarray(T_air, dtype=float)
    if tau_p_s <= 0:
        return air.copy()
    out = np.empty_like(air)
    if len(air) == 0:
        return out
    gain = 1.0 - np.exp(-np.diff(t) / tau_p_s)
    p = air[0] if T0 is None else float(T0)
    out[0] = p
    for k in range(1, len(air)):
        p += gain[k - 1] * (air[k] - p)
        out[k] = p
    return out


def _product_steps(air: Iterator[tuple[float, float]], P0: float, tau_p_s: float,
                   dt: float) -> Iterator[tuple[float, float]]:
    """Pass an air trajectory ``(t, T_air)`` with step ``dt`` through the product lag."""
    gain = 1.0 - np.exp(-dt / tau_p_s) if tau_p_s > 0 else 1.0
    t, _ = next(air)
    p = P0
    yield t, p
    for t, T in air:
        p += gain * (T - p)
        yield t, p


def product_time(T0: float, P0: float, tau: float, T_out: float, m_ice: float, hp: float,
                 t_lim: float, cfg: SafeTimeConfig, probe: ProductProbeConfig = PRODUCT_PROBE) -> float:
    """Seconds until the product reaches ``t_lim`` (inf if not within ``cfg.max_sim_h``).

    Air from the M2 model (air at ``T0``, product at ``P0`` at the cut) with ``C = probe.C_air``.
    """
    air_cfg = replace(cfg, C=probe.C_air)
    steps = safetime.room_steps(T0, tau, T_out, air_cfg, m_ice, hp)
    return safetime.first_crossing(_product_steps(steps, P0, probe.tau_p_s, cfg.sim_dt), t_lim)


def probe_at(df: pd.DataFrame, t_s: float, probe: ProductProbeConfig = PRODUCT_PROBE) -> float:
    """Virtual probe value at ``t_s`` from the measured air of ``df`` (rows up to ``t_s``); NaN if none."""
    past = df[df.t <= t_s]
    if past.empty:
        return np.nan
    return float(product_estimate(past.t.to_numpy(), past.T_room.to_numpy(), probe.tau_p_s)[-1])


def product_forecast(df: pd.DataFrame, t_cut_s: float, m_ice: float, tau_info: Mapping | None,
                     cfg: SafeTimeConfig, probe: ProductProbeConfig = PRODUCT_PROBE,
                     limits: Sequence[float] = DEFAULT_LIMITS) -> dict:
    """Live forecast of the minutes until the PRODUCT reaches each limit. Never raises on data shortage.

    Same window, ``T0``, ``T_out`` and ``status`` semantics as :func:`coldroom.safetime.forecast`
    (``ok``, ``power_back``, ``insufficient_data``, ``no_tau``; all values NaN when no estimate).
    The probe value at the cut uses the air rows up to the cut (without history it starts at
    the air temperature of the first row).

    Args:
        df: normalised frame (:func:`coldroom.safetime.load`) holding data up to now.
        t_cut_s: start of the cut in seconds of ``df.t``.
        m_ice: kg of ice (PCM) in the room.
        tau_info: tau estimate from :func:`coldroom.safetime.estimate_tau` (or None).
        cfg: safe-time settings (PCM conductance, band, forward-model step).
        probe: virtual probe settings.
        limits: product limits in degC.

    Returns:
        ``P0_C`` (probe at the cut), ``status`` and, per limit ``L`` (key ``prod_<L>C``):
        ``prod_<L>C_min`` (M2 air trajectory through the lag), ``prod_<L>C_lo_min`` /
        ``prod_<L>C_hi_min`` (lowest / highest over the M2 band corners of
        :func:`coldroom.safetime.band_corners`; NaN when tau has no standard error).
    """
    est, status = safetime.live_estimate(df, t_cut_s, m_ice, tau_info, cfg)
    out: dict = {"P0_C": np.nan, "status": status}
    names = [f"{key(lim)}{s}_min" for lim in limits for s in ("", "_lo", "_hi")]
    out.update({n: np.nan for n in names})
    if est is None:
        return out
    T0, T_out = est["T0_C"], est["T_out_C"]
    P0 = probe_at(df, t_cut_s, probe)
    P0 = T0 if not np.isfinite(P0) else P0
    tau, se = tau_info["tau"], float(tau_info.get("se", np.nan))
    hp = cfg.ua_pcm_kg * m_ice
    corners = safetime.band_corners(tau, se, hp, m_ice, cfg)
    out["P0_C"] = P0
    for lim in limits:
        k = key(lim)
        out[f"{k}_min"] = product_time(T0, P0, tau, T_out, m_ice, hp, lim, cfg, probe) / 60.0
        band = [product_time(T0, P0, tc, T_out, m_ice, hc, lim, cfg, probe) / 60.0 for tc, hc in corners]
        if band:
            out[f"{k}_lo_min"], out[f"{k}_hi_min"] = min(band), max(band)
    return out
