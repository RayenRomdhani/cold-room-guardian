"""Alerts of a live or replayed recording: ``alerts_for`` with the food safe time and maintenance rules.

Shared by the dashboard, the alert engine and the Telegram bot so that all three compute the
same records (same ids) from the same data:

* the forecaster is :func:`coldroom.alerts.with_product` around :func:`product_forecaster`
  (virtual food probe, :func:`coldroom.product.product_forecast`), so ``safe_time_min`` is the
  FOOD safe time (product reaches 8 degC) and ``air_safe_time_min`` the air one;
* tau (how fast the room warms): with no ice it is learned from the OFF cycles before the cut;
  with ice packs it is a commissioning tau learned once on a no-PCM history
  (:func:`commissioning_tau`), because :func:`coldroom.safetime.estimate_tau` assumes a room
  without PCM and would count the ice twice;
* the band of the food safe time is the EMPIRICAL one: forecast - margin_lo .. forecast +
  margin_hi, with the margins measured on separate test cuts by ``scripts/run_all.py``
  (``results/safetime_margins.json`` or ``results/table_safetime.csv``, :func:`load_margins`).
  Margins exist only for the tested ice loads (0, 3, 6 kg); for any other load, or without the
  results file, no band is given (:class:`Band`);
* the maintenance hints come from the detection rules of :mod:`coldroom.detection`, with the
  normal profile learned once from the twin's normal run (``data/generated/normal.csv``, or a
  fresh v2 twin run when that file has not been generated); one hint per rule per recording.
"""
from __future__ import annotations

import functools
import json
import logging
import warnings
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from coldroom import detection, product, safetime, twin_v2
from coldroom.alerts import Alert, Forecaster, air_forecaster, alerts_for, with_product
from coldroom.config import (DETECTION_TWIN, EVALUATION, LIMITS, PRODUCT_PROBE, ProductProbeConfig,
                             SafeTimeConfig)
from coldroom.features import cycle_features

LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
NORMAL_CSV = ROOT / "data" / "generated" / "normal.csv"
#: Detection rules that become maintenance alerts (the other rules duplicate sensor alerts).
MAINTENANCE_RULES = ("fouled_condenser", "refrigerant_leak")
#: Key prefix of the headline product limit (8 degC), e.g. ``prod_8C``.
P8 = product.key(LIMITS.T_high)
#: kg of ice -> case name of the safe-time evaluation (config.PCM.cases).
CASES = {0.0: "no_pcm", 3.0: "pcm_3kg", 6.0: "pcm_6kg"}

Margins = dict[float, tuple[float, float]]

#: Hours of normal running before the cut in the test cuts the margins were measured on. The
#: safe-time sweep (coldroom.evaluation._sweep_rows) starts each cut at
#: ``EVALUATION.safetime_onset_h + offset`` with offsets >= 0, so every tested cut had at least
#: this much history. (``EVALUATION.history_h`` is the separate no-PCM history tau is learned on.)
TESTED_HISTORY_H = EVALUATION.safetime_onset_h


# =============== margins (empirical band) ===============
@dataclass(frozen=True)
class Band:
    """Validated range of the food safe time for one ice load.

    ``margins``: ``limit degC -> (margin_lo_min, margin_hi_min)``, empty when not validated.
    ``covered`` / ``n``: test cuts whose true time fell inside the band (8 degC limit).
    """

    m_ice: float
    margins: Margins = field(default_factory=dict)
    covered: int | None = None
    n: int | None = None
    source: str = ""

    @property
    def validated(self) -> bool:
        """True when the 8 degC margins are known."""
        return LIMITS.T_high in self.margins

    def history_warning(self, history_h: float | None) -> str | None:
        """Amber warning when ice packs are used with less pre-cut history than the tested cuts.

        None at 0 kg (tau and the window come from the same kind of history as the tests), when
        the range is not validated anyway, or when the history is long enough.
        """
        if self.m_ice <= 0 or not self.validated or history_h is None or history_h >= TESTED_HISTORY_H:
            return None
        return (f"Range tested after ≥{TESTED_HISTORY_H:g} h of normal running; only "
                f"{history_h:.1f} h available. Plan for a shorter time.")

    def range_texts(self, history_h: float | None) -> tuple[str | None, str | None]:
        """``(label, warning)``: the coverage label, replaced by the warning when it applies."""
        warning = self.history_warning(history_h)
        return (None, warning) if warning else (self.label(), None)

    def label(self) -> str:
        """Text shown next to the range on the screen and in Telegram."""
        if not self.validated:
            return f"range not validated for {self.m_ice:g} kg"
        if self.covered is not None and self.n:
            return f"covered {self.covered}/{self.n} test cuts"
        return "range measured on test cuts"


def _covered(coverage: float, n: float) -> tuple[int | None, int | None]:
    """``(covered, n)`` from a coverage given as a share (<= 1) or a count."""
    if not (np.isfinite(coverage) and np.isfinite(n) and n > 0):
        return None, None
    return (int(round(coverage * n)) if coverage <= 1 else int(coverage)), int(n)


def _from_json(path: Path, case: str) -> tuple[Margins, int | None, int | None] | None:
    """Margins of ``case`` from ``{case: {limit_C: {margin_lo_min, margin_hi_min, coverage, n}}}``."""
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get(case)
    if not isinstance(rows, dict):
        return None
    margins, cov = {}, (None, None)
    for lim, r in rows.items():
        try:
            float(lim)
        except ValueError:
            continue                          # other keys of the case (e.g. "pcm_kg")
        if not isinstance(r, dict):
            continue
        lo, hi = float(r.get("margin_lo_min", np.nan)), float(r.get("margin_hi_min", np.nan))
        if np.isfinite(lo) and np.isfinite(hi):
            margins[float(lim)] = (lo, hi)
            if float(lim) == LIMITS.T_high:
                cov = _covered(float(r.get("coverage", np.nan)), float(r.get("n", np.nan)))
    return margins, *cov


def _from_csv(path: Path, case: str) -> tuple[Margins, int | None, int | None] | None:
    """Margins of ``case`` from the headline rows (probe ambient, product) of table_safetime.csv."""
    from coldroom.evaluation import margins_for   # heavy module, imported only when needed
    t = pd.read_csv(path)
    t = t[(t.role == "headline") & (t.ambient == "probe") & (t.target == "product")]
    if t.empty:
        return None
    margins = margins_for(t.set_index(["case", "limit_C"]), case)
    row = t[(t.case == case) & (t.limit_C == LIMITS.T_high)]
    cov = (None, None)
    if len(row):
        cov = _covered(float(row.emp_band_coverage.iloc[0]), float(row.n_valid.iloc[0]))
    return margins, *cov


def load_margins(m_ice: float, results: Path = RESULTS) -> Band:
    """Empirical band of the food safe time for ``m_ice`` kg of ice packs.

    ``results/safetime_margins.json`` is preferred; ``results/table_safetime.csv`` is used
    otherwise. Only the tested loads (:data:`CASES`) have margins; anything else, a missing or
    unreadable file, gives a :class:`Band` that is not validated.
    """
    case = CASES.get(float(m_ice))
    if case is None:
        return Band(float(m_ice))
    for name, reader in (("safetime_margins.json", _from_json), ("table_safetime.csv", _from_csv)):
        path = Path(results) / name
        if not path.exists():
            continue
        try:
            got = reader(path, case)
        except (ValueError, KeyError, AttributeError, TypeError) as exc:
            LOG.warning("cannot read %s: %s", path, exc)
            continue
        if got is not None and got[0]:
            return Band(float(m_ice), got[0], got[1], got[2], name)
    return Band(float(m_ice))


@functools.lru_cache(maxsize=4)
def fallback_mae_range(results: Path = RESULTS) -> tuple[float, float] | None:
    """``(min, max)`` MAE in minutes of the food forecast without the ambient probe (25 degC assumed)."""
    path = Path(results) / "table_safetime.csv"
    try:
        t = pd.read_csv(path)
        t = t[t.role.str.startswith("sensitivity: no ambient probe") & (t.target == "product")
              & (t.limit_C == LIMITS.T_high)]
        return (float(t.MAE_min.min()), float(t.MAE_min.max())) if len(t) else None
    except (OSError, ValueError, AttributeError, KeyError):
        return None


def no_ambient_warning() -> str:
    """Warning shown when the outside probe is missing (MAE range read from results/)."""
    mae = fallback_mae_range()
    tail = f" (MAE {mae[0]:.0f}-{mae[1]:.0f} min in tests)" if mae else ""
    return f"No ambient probe: forecast assumes 25 °C and is optimistic{tail}."


# =============== tau ===============
@functools.lru_cache(maxsize=1)
def commissioning_tau() -> dict | None:
    """tau learned once on a no-PCM normal history of the twin (:func:`coldroom.evaluation.history_tau`).

    On a real room this is the commissioning step: log a day without ice packs. None if it
    cannot be learned.
    """
    from coldroom.evaluation import history_tau
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return dict(history_tau())
    except ValueError as exc:
        LOG.warning("commissioning tau not available: %s", exc)
        return None


def product_forecaster(m_ice: float, cfg: SafeTimeConfig | None = None,
                       probe: ProductProbeConfig = PRODUCT_PROBE, margins: Margins | None = None,
                       tau_info: Mapping | None = None) -> Forecaster:
    """Product (food) forecaster for :func:`coldroom.alerts.with_product`. Never raises.

    tau: ``tau_info`` when given; else, only with no ice, learned from the OFF cycles before the
    cut (same rule as :func:`coldroom.alerts.cut_forecast`). The 8 degC band is the empirical one
    when ``margins`` has the 8 degC entry; ``band`` in the result is ``empirical`` only when its
    values are finite, else ``none`` (no band, never the parameter band).
    """
    cfg = cfg or SafeTimeConfig()

    def forecast(df: pd.DataFrame, t_cut_s: float) -> dict:
        try:
            norm = safetime.load(df, cfg)
        except ValueError:
            return {"status": "insufficient_data", "band": "none"}
        tau = tau_info
        if tau is None and m_ice == 0:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    tau = safetime.estimate_tau(norm, cfg, h_stop=t_cut_s, allow_cut=False)
                except ValueError:
                    tau = None
        out = product.product_forecast(norm, t_cut_s, m_ice, tau, cfg, probe, margins=margins)
        finite = np.isfinite([out[f"{P8}_lo_min"], out[f"{P8}_hi_min"]]).all()
        out["band"] = "empirical" if finite else "none"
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


# =============== maintenance ===============
class Detector:
    """Maintenance rules of :mod:`coldroom.detection` on a growing recording (profile learned once).

    Only the FIRST event of each rule is kept: one hint per fault per recording (the rules
    fire again on every later cycle while the fault lasts).
    """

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
        """First ``(rule, t_s)`` of each maintenance rule (seconds from the first row); [] when unusable."""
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
        first: dict[str, float] = {}
        for r, t in sorted(((r, float(t)) for r, t in ev if r in MAINTENANCE_RULES), key=lambda e: e[1]):
            first.setdefault(r, t)
        out = sorted(first.items(), key=lambda e: e[1])
        self._cache = (key, out)
        return out


# =============== analyzer ===============
class Analyzer:
    """Alerts of a recording with the food safe time (and maintenance hints when enabled).

    :attr:`band` is the validated range for this ice load (label for the screen). :meth:`alerts`
    never raises: on an unexpected error it logs it, keeps the previous result and puts the
    reason in :attr:`error` (the screen must keep running on stage).
    """

    def __init__(self, m_ice: float = 0.0, room: str = "room-1", maintenance: bool = True,
                 detector: Detector | None = None, band: Band | None = None,
                 tau_info: Mapping | None = None) -> None:
        """``m_ice``: kg of ice / PCM; ``band`` / ``tau_info`` override :func:`load_margins` /
        :func:`commissioning_tau` (tests)."""
        self.m_ice, self.room = float(m_ice), room
        self.band = band if band is not None else load_margins(self.m_ice)
        tau = tau_info if tau_info is not None else (commissioning_tau() if self.m_ice > 0 else None)
        self.tau_info = tau
        cfg = SafeTimeConfig()
        self.forecaster = memoised(with_product(
            product_forecaster(self.m_ice, cfg, margins=self.band.margins or None, tau_info=tau),
            air_forecaster(self.m_ice, cfg, tau_info=tau)))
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
