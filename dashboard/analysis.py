"""Alerts of a live or replayed recording: ``alerts_for`` with the food safe time and maintenance rules.

Shared by the dashboard, the alert engine and the Telegram bot so that all three compute the
same records (same ids) from the same data:

* the forecaster is :func:`coldroom.alerts.with_product` around :func:`product_forecaster`
  (virtual food probe, :func:`coldroom.product.product_forecast`), so ``safe_time_min`` is the
  FOOD safe time (product reaches 8 degC) and ``air_safe_time_min`` the air one;
* the maintenance hints come from the detection rules of :mod:`coldroom.detection`, with the
  normal profile learned once from the twin's normal run (``data/generated/normal.csv``, or a
  fresh v2 twin run when that file has not been generated).

Band of the food safe time: ``coldroom.product`` gives an empirical band only when forecast-error
margins are passed (fitted by ``coldroom.evaluation.fit_margins`` on a sweep of separate cuts,
too slow to run here and not saved in ``results/``). Without margins the band shown is the
parameter-uncertainty band of the same forecast (``prod_8C_param_lo_min`` /
``prod_8C_param_hi_min``: tau +- 2 se x UA_pcm +- 20 %); it does not include the model-form error.
"""
from __future__ import annotations

import logging
import warnings
from collections.abc import Callable, Mapping
from pathlib import Path

import numpy as np
import pandas as pd

from coldroom import detection, product, safetime, twin_v2
from coldroom.alerts import Alert, Forecaster, air_forecaster, alerts_for, with_product
from coldroom.config import DETECTION_TWIN, LIMITS, PRODUCT_PROBE, ProductProbeConfig, SafeTimeConfig
from coldroom.features import cycle_features

LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
NORMAL_CSV = ROOT / "data" / "generated" / "normal.csv"
#: Detection rules that become maintenance alerts (the other rules duplicate sensor alerts).
MAINTENANCE_RULES = ("fouled_condenser", "refrigerant_leak")
#: Key prefix of the headline product limit (8 degC), e.g. ``prod_8C``.
P8 = product.key(LIMITS.T_high)


def product_forecaster(m_ice: float, cfg: SafeTimeConfig | None = None,
                       probe: ProductProbeConfig = PRODUCT_PROBE,
                       margins: Mapping[float, tuple[float, float]] | None = None) -> Forecaster:
    """Product (food) forecaster for :func:`coldroom.alerts.with_product`. Never raises.

    tau is learned from the OFF cycles before the cut (as :func:`coldroom.alerts.cut_forecast`
    does for the air). Without ``margins`` the 8 degC band is the parameter band (module doc);
    ``band`` in the result says which one it is.
    """
    cfg = cfg or SafeTimeConfig()

    def forecast(df: pd.DataFrame, t_cut_s: float) -> dict:
        try:
            norm = safetime.load(df, cfg)
        except ValueError:
            return {"status": "insufficient_data"}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                tau = safetime.estimate_tau(norm, cfg, h_stop=t_cut_s, allow_cut=False)
            except ValueError:
                tau = None
        out = product.product_forecast(norm, t_cut_s, m_ice, tau, cfg, probe, margins=margins)
        out["band"] = "empirical"
        if not np.isfinite(out[f"{P8}_lo_min"]) and np.isfinite(out[f"{P8}_param_lo_min"]):
            out[f"{P8}_lo_min"] = out[f"{P8}_param_lo_min"]
            out[f"{P8}_hi_min"] = out[f"{P8}_param_hi_min"]
            out["band"] = "parameter"
        return out
    return forecast


def memoised(fc: Forecaster) -> Forecaster:
    """Forecaster that remembers its results by (first time, last time, rows, cut time).

    ``alerts_for`` calls the forecaster with the data up to the end of the forecast window
    only, so once that window is complete the key no longer changes and the forecast is reused
    on every later refresh.
    """
    cache: dict[tuple, Mapping] = {}

    def run(df: pd.DataFrame, t_cut_s: float) -> Mapping:
        key = (str(df["timestamp"].iloc[0]), str(df["timestamp"].iloc[-1]), len(df), round(t_cut_s, 3))
        if key not in cache:
            if len(cache) > 64:          # choice: a few cuts per recording at most
                cache.clear()
            cache[key] = fc(df, t_cut_s)
        return cache[key]
    return run


class Detector:
    """Maintenance rules of :mod:`coldroom.detection` on a growing recording (profile learned once)."""

    def __init__(self, normal_csv: Path = NORMAL_CSV, cfg=DETECTION_TWIN,
                 normal_frame: Callable[[], pd.DataFrame] | None = None) -> None:
        """``normal_frame`` overrides the source of the normal run (tests)."""
        self.cfg, self.normal_csv, self._normal_frame = cfg, Path(normal_csv), normal_frame
        self._profile = None
        self._cache: tuple[tuple, list] | None = None

    def profile(self):
        """Normal profile (learned on first use)."""
        if self._profile is None:
            if self._normal_frame is not None:
                src = self._normal_frame()
            elif self.normal_csv.exists():
                src = self.normal_csv
            else:
                LOG.info("%s not found: learning the normal profile on a v2 twin run", self.normal_csv)
                src = twin_v2.simulate("normal")
            d = detection.load(src, self.cfg)
            self._profile = detection.learn_profile([(d, cycle_features(d))], self.cfg)
        return self._profile

    def events(self, df: pd.DataFrame) -> list[tuple[str, float]]:
        """``(rule, t_s)`` of the maintenance rules (seconds from the first row); [] when unusable."""
        key = (str(df["timestamp"].iloc[0]), str(df["timestamp"].iloc[-1]), len(df)) if len(df) else ()
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1]
        try:
            prof = self.profile()
            d = detection.load(df, self.cfg)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ev = detection.all_rule_events(d, prof.derive(cycle_features(d)), prof, self.cfg)
        except (ValueError, KeyError, IndexError):
            ev = []
        out = [(r, float(t)) for r, t in ev if r in MAINTENANCE_RULES]
        self._cache = (key, out)
        return out


class Analyzer:
    """Alerts of a recording with the food safe time (and maintenance hints when enabled).

    :meth:`alerts` never raises: on an unexpected error it logs it, keeps the previous result
    and puts the reason in :attr:`error` (the screen must keep running on stage).
    """

    def __init__(self, m_ice: float = 0.0, room: str = "room-1", maintenance: bool = True,
                 detector: Detector | None = None) -> None:
        """``m_ice``: kg of ice / PCM in the room; ``maintenance``: run the detection rules."""
        self.m_ice, self.room = float(m_ice), room
        self.forecaster = memoised(with_product(product_forecaster(self.m_ice),
                                                air_forecaster(self.m_ice)))
        self.detector = (detector or Detector()) if maintenance else None
        self.error: str | None = None
        self._last: list[Alert] = []
        self._key: tuple = ()

    def alerts(self, df: pd.DataFrame) -> list[Alert]:
        """``alerts_for`` of ``df`` (all records up to its last row, sorted by time)."""
        if len(df) < 2:
            return []
        key = (str(df["timestamp"].iloc[0]), str(df["timestamp"].iloc[-1]), len(df))
        if key == self._key:
            return self._last
        room = self.room
        if "room" in df and isinstance(df["room"].iloc[-1], str):
            room = df["room"].iloc[-1]
        cols = [c for c in df.columns if c != "room"]
        try:
            det = self.detector.events(df[cols]) if self.detector else None
            got = alerts_for(df[cols], detections=det, forecaster=self.forecaster, room=room,
                             m_ice=self.m_ice)
        except Exception as exc:     # noqa: BLE001 - the live screen must survive bad data
            LOG.exception("alert computation failed")
            self.error = f"{type(exc).__name__}: {exc}"
            return self._last
        self.error, self._last, self._key = None, got, key
        return got

