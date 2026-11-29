"""Virtual product probe and product safe-time forecast after a power cut.

The firmware measures the AIR temperature only, while the food-safety limit (8 degC headline,
4 degC sensitivity) applies to the PRODUCT. The virtual probe estimates the product temperature
as a first-order lag of the measured air, ``dP/dt = (T_air - P) / tau_p`` with
``tau_p = C_prod / h_ap`` (:class:`coldroom.config.ProductProbeConfig`, an ASSUMPTION taken from
the v2 twin's air/product split). It is what a food-simulant probe (a DS18B20 in a glycol bottle)
would read.

The forecast integrates a two-node room (:func:`coldroom.safetime.room_steps` with a product
node): air ``C_air`` with ``UA = C_air / tau`` (on a two-node room the OFF-cycle tau is the
air-node time constant), product ``C_prod`` coupled by ``h_ap``, cooling off, ice as in the M2
model (fully frozen at the cut, assumed conductance). It starts from ``T0`` (M1 intercept of the
first minutes of the cut) and the probe value at the cut; ``T_out`` comes from the data. On a
lumped room (``two_node`` False) the product is the room air.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

import numpy as np
import pandas as pd

from coldroom import safetime
from coldroom.config import LIMITS, PRODUCT_PROBE, ProductProbeConfig, SafeTimeConfig

#: Product limits forecast by default (headline first).
DEFAULT_LIMITS = (LIMITS.T_high, LIMITS.T_low)
#: Suffixes of the per-limit result keys: estimate, empirical band, parameter-uncertainty band.
BAND_SUFFIXES = ("", "_lo", "_hi", "_param_lo", "_param_hi")
#: ``limit degC -> (margin_lo_min, margin_hi_min)``: empirical forecast-error margins.
Margins = Mapping[float, tuple[float, float]]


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


def product_time(T0: float, P0: float, tau: float, T_out: float, m_ice: float, hp: float,
                 t_lim: float, cfg: SafeTimeConfig, probe: ProductProbeConfig = PRODUCT_PROBE) -> float:
    """Seconds until the product reaches ``t_lim`` (inf if not within ``cfg.max_sim_h``).

    Two-node forward model (air at ``T0``, product at ``P0`` at the cut); on a lumped room the
    product is the room air and ``P0`` is not used.
    """
    room_cfg = replace(cfg, C=probe.C_air)
    if not probe.two_node:
        return safetime.first_crossing(safetime.room_steps(T0, tau, T_out, room_cfg, m_ice, hp), t_lim)
    steps = safetime.room_steps(T0, tau, T_out, room_cfg, m_ice, hp, (probe.C_prod, probe.h_ap, P0))
    return safetime.first_crossing(steps, t_lim, k=2)


def probe_at(df: pd.DataFrame, t_s: float, probe: ProductProbeConfig = PRODUCT_PROBE) -> float:
    """Virtual probe value at ``t_s`` from the measured air of ``df`` (rows up to ``t_s``); NaN if none."""
    past = df[df.t <= t_s]
    if past.empty:
        return np.nan
    return float(product_estimate(past.t.to_numpy(), past.T_room.to_numpy(), probe.tau_p_s)[-1])


def empirical_band(est_min: float, margin: tuple[float, float] | None) -> tuple[float, float]:
    """``(est - margin_lo, est + margin_hi)``; NaN when no margin is available."""
    if margin is None:
        return np.nan, np.nan
    return est_min - margin[0], est_min + margin[1]


def product_forecast(df: pd.DataFrame, t_cut_s: float, m_ice: float, tau_info: Mapping | None,
                     cfg: SafeTimeConfig, probe: ProductProbeConfig = PRODUCT_PROBE,
                     limits: Sequence[float] = DEFAULT_LIMITS, margins: Margins | None = None) -> dict:
    """Live forecast of the minutes until the PRODUCT reaches each limit. Never raises on data shortage.

    Same window, ``T0``, ``T_out`` and ``status`` semantics as :func:`coldroom.safetime.forecast`
    (``ok``, ``power_back``, ``insufficient_data``, ``no_tau``; all values NaN when no estimate).
    The probe value at the cut uses the air rows up to the cut (without history it starts at
    the air temperature at the cut).

    Args:
        df: normalised frame (:func:`coldroom.safetime.load`) holding data up to now.
        t_cut_s: start of the cut in seconds of ``df.t``.
        m_ice: kg of ice (PCM) in the room.
        tau_info: tau estimate from :func:`coldroom.safetime.estimate_tau` (or None).
        cfg: safe-time settings (PCM conductance, band, forward-model step).
        probe: virtual probe and two-node model settings.
        limits: product limits in degC.
        margins: empirical forecast-error margins per limit (fitted on separate cuts by
            :func:`coldroom.evaluation.fit_margins`, see :func:`coldroom.evaluation.margins_for`).

    Returns:
        ``P0_C`` (probe at the cut), ``status`` and, per limit ``L`` (key ``prod_<L>C``):

        - ``prod_<L>C_min``: forecast;
        - ``prod_<L>C_lo_min`` / ``prod_<L>C_hi_min``: empirical band, forecast - margin_lo and
          forecast + margin_hi (the band to show); NaN when ``margins`` has no entry for L;
        - ``prod_<L>C_param_lo_min`` / ``prod_<L>C_param_hi_min``: parameter uncertainty only
          (lowest / highest over the tau x UA_pcm corners of :func:`coldroom.safetime.band_corners`;
          NaN when tau has no standard error); it does not include the model-form error.
    """
    est, status = safetime.live_estimate(df, t_cut_s, m_ice, tau_info, cfg)
    out: dict = {"P0_C": np.nan, "status": status}
    out.update({f"{key(lim)}{s}_min": np.nan for lim in limits for s in BAND_SUFFIXES})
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
        out[f"{k}_lo_min"], out[f"{k}_hi_min"] = empirical_band(out[f"{k}_min"], (margins or {}).get(lim))
        band = [product_time(T0, P0, tc, T_out, m_ice, hc, lim, cfg, probe) / 60.0 for tc, hc in corners]
        if band:
            out[f"{k}_param_lo_min"], out[f"{k}_param_hi_min"] = min(band), max(band)
    return out
