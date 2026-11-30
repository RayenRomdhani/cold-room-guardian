"""Two-scale validation against published data.

Bench scale
    The literature curves extracted by Group 3 (``data/literature/groupe3_dataset.csv``) are
    small cabinets and freezers, not walk-in rooms. The first-order model that the twin and the
    safe-time module rely on, ``T = T_inf - (T_inf - T0) exp(-t/tau)``, is fitted to every
    power-cut warming curve (type B, no PCM; type C, with PCM). This shows whether the model
    FORM fits measured warming data and gives tau and the fit error. Curves with a PCM of known
    mass and latent heat are also fitted with the room + PCM model of
    :func:`coldroom.safetime.forward_time`.

Room scale
    The twin's walk-in parameters (:class:`coldroom.config.RoomParams` and friends) are compared
    with the published values in ``data/literature/walkin_ranges.csv`` (built from the project
    evidence file, each row with its reference). Rows the literature search did not find stay
    "not found"; nothing is filled in.

Assumptions (each is restated where it is used):

* the warming segment of a curve runs from its minimum to its end (time reset to 0 there);
* a curve is a warming curve when, after its minimum, it never falls more than
  ``WARMING_TOL_C`` below its running maximum (digitisation noise tolerance);
* digitised points are treated as exact, so the RMSE includes the digitisation error;
* PCM model: the PCM is fully frozen at its melting point at t = 0 (as in ``forward_time``),
  1 kg per litre of aqueous PCM, melting point and latent heat read from the dataset text.
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import curve_fit, least_squares

from coldroom.config import (FAULTS, LIMITS, PCM, ROOM, V2_PARAMS, FaultParams, Limits, PCMParams,
                             RoomParams, SafeTimeConfig, V2Params)
from coldroom.safetime import forward_time
from coldroom.twin import theory_cycle

#: Folder of the literature files (repository ``data/literature``).
LIT_DIR = Path(__file__).resolve().parents[2] / "data" / "literature"
#: Hours per unit of the dataset ``time_unit`` column.
HOURS_PER_UNIT = {"h": 1.0, "min": 1.0 / 60.0, "s": 1.0 / 3600.0}
#: Catalogue columns copied from the dataset (one value per curve).
CATALOGUE_COLUMNS = ("curve_id", "data_type", "data_type_name", "source_short", "ref_ieee", "link",
                     "equipment", "volume", "ambient_C", "case", "pcm_type", "pcm_amount", "quantity",
                     "unit", "time_unit", "where_in_source", "status")
#: ASSUMPTION: digitisation noise tolerance (degC) of the warming-curve test.
WARMING_TOL_C = 1.0
#: ASSUMPTION: aqueous PCM density, kg per litre, to turn the dataset volumes into masses.
PCM_KG_PER_L = 1.0
#: Number of temperature levels at which the PCM model is evaluated (see :func:`pcm_curve`).
PCM_LEVELS = 50
#: Step (s) of the forward model in the PCM fits; small against the cabinet time constants
#: (about 0.4-0.6 h), so the explicit-Euler error stays well below the digitisation error.
PCM_SIM_DT_S = 30.0
#: ASSUMPTION: a single-point published value counts as "comparable" when the twin value is
#: within this relative distance of it (single values have no published spread).
POINT_TOL = 0.20
_FLOAT_FMT = "%.10g"


# =============== dataset and curves ===============
def load_dataset(path: str | Path) -> pd.DataFrame:
    """Read Group 3's dataset (UTF-8 with BOM) unchanged.

    Raises:
        ValueError: a column needed by the curve export is missing.
    """
    ds = pd.read_csv(path, encoding="utf-8-sig")
    missing = set(CATALOGUE_COLUMNS) | {"time", "value"}
    missing -= set(ds.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}")
    return ds


def curve_ids(ds: pd.DataFrame, types: tuple[str, ...] | None = None) -> list[str]:
    """Curve ids in order of first appearance, optionally restricted to some data types."""
    rows = ds[ds.curve_id.notna()]
    if types is not None:
        rows = rows[rows.data_type.isin(types)]
    return list(dict.fromkeys(rows.curve_id))


def curve(ds: pd.DataFrame, cid: str) -> tuple[np.ndarray, np.ndarray]:
    """``(time in hours, value)`` of one curve, sorted by time."""
    g = ds[ds.curve_id == cid].sort_values("time", kind="stable")
    unit = g.time_unit.iloc[0]
    if unit not in HOURS_PER_UNIT:
        raise ValueError(f"{cid}: unknown time unit '{unit}'")
    return g.time.to_numpy(float) * HOURS_PER_UNIT[unit], g.value.to_numpy(float)


# =============== references ===============
def load_ref_map(path: str | Path = LIT_DIR / "ref_map.csv") -> pd.DataFrame:
    """Merged reference list (``final_ref, source_short, year, full_citation_ieee, group3_ref,
    research_ref, link``); all columns read as text, unknown fields empty."""
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def split_refs(refs: object) -> list[str]:
    """``"[1],[4],[6]"`` -> ``["[1]", "[4]", "[6]"]``; empty or NaN -> ``[]``."""
    return re.findall(r"\[\d+\]", refs) if isinstance(refs, str) else []


def to_final_ref(refs: object, ref_map: pd.DataFrame, column: str) -> str:
    """Translate references of one numbering (``group3_ref`` or ``research_ref``) to ``final_ref``.

    Raises:
        KeyError: a reference has no row in ``ref_map``.
    """
    lookup = dict(zip(ref_map[column], ref_map.final_ref))
    lookup.pop("", None)
    return ",".join(lookup[r] for r in split_refs(refs))


def cite(final_refs: object, ref_map: pd.DataFrame) -> str:
    """Report-level citation ``"source_short year [final_ref]"`` (year omitted when already in the
    short name, ``n.d.`` (no date) when unknown); several references are joined with ``"; "``."""
    rows = ref_map.set_index("final_ref")
    out = []
    for r in split_refs(final_refs):
        name, year = rows.at[r, "source_short"], rows.at[r, "year"]
        out.append(" ".join(x for x in (name, "" if year and year in name else (year or "n.d."), r) if x))
    return "; ".join(out)


def export_curves(ds: pd.DataFrame, out_dir: str | Path, ref_map: pd.DataFrame | None = None) -> pd.DataFrame:
    """Write one CSV per curve (``time_h, value, unit``) and return the catalogue.

    The catalogue has one row per curve with its source fields (``CATALOGUE_COLUMNS``), the
    merged reference ``final_ref`` (from ``ref_map``, default ``data/literature/ref_map.csv``),
    the number of points and the file name. Values are written unchanged; only time is converted.
    """
    ref_map = load_ref_map() if ref_map is None else ref_map
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for cid in curve_ids(ds):
        g = ds[ds.curve_id == cid]
        t_h, v = curve(ds, cid)
        unit = g.sort_values("time", kind="stable").unit.to_numpy()
        pd.DataFrame({"time_h": t_h, "value": v, "unit": unit}).to_csv(
            out / f"{cid}.csv", index=False, float_format=_FLOAT_FMT, lineterminator="\n")
        first = g.iloc[0]
        rows.append({**{c: first[c] for c in CATALOGUE_COLUMNS},
                     "final_ref": to_final_ref(first.ref_ieee, ref_map, "group3_ref"), "n_points": len(g),
                     "file": f"curves/{cid}.csv"})
    return pd.DataFrame(rows)


def build_literature(root: str | Path = LIT_DIR) -> pd.DataFrame:
    """Regenerate ``curves/`` and ``data_catalogue.csv`` from ``groupe3_dataset.csv`` in ``root``."""
    root = Path(root)
    cat = export_curves(load_dataset(root / "groupe3_dataset.csv"), root / "curves")
    cat.to_csv(root / "data_catalogue.csv", index=False, lineterminator="\n")
    return cat


# =============== bench scale: first-order fit ===============
@dataclasses.dataclass(frozen=True)
class FitResult:
    """First-order fit ``T = T_inf - (T_inf - T0) exp(-t/tau)``."""

    tau_h: float
    T_inf_C: float
    T0_C: float
    rmse_C: float
    r2: float
    n: int


def _fit_quality(T: np.ndarray, model: np.ndarray) -> tuple[float, float]:
    """``(RMSE, coefficient of determination R2)`` of a model against data."""
    r = T - model
    ss_tot = float(np.sum((T - T.mean()) ** 2))
    return float(np.sqrt(np.mean(r ** 2))), (1.0 - float(np.sum(r ** 2)) / ss_tot if ss_tot > 0 else np.nan)


def first_order(t_h: np.ndarray, tau_h: float, T0_C: float, T_inf_C: float) -> np.ndarray:
    """First-order warming curve ``T = T_inf - (T_inf - T0) exp(-t/tau)`` at times ``t_h`` (h)."""
    return T_inf_C - (T_inf_C - T0_C) * np.exp(-np.asarray(t_h, float) / tau_h)


def fit_warming(t_h: np.ndarray, T_C: np.ndarray, T_amb_C: float | None) -> FitResult:
    """Least-squares first-order fit (scipy ``curve_fit``).

    Args:
        t_h: time in hours from the start of the warming segment.
        T_C: temperature (degC).
        T_amb_C: ambient temperature; when given, ``T_inf`` is fixed to it (the closed-room
            model the twin and the safe-time module use), otherwise ``T_inf`` is fitted too.
    """
    t, T = np.asarray(t_h, float), np.asarray(T_C, float)
    tau0 = max((t[-1] - t[0]) / 3.0, 1e-3)
    if T_amb_C is not None:
        def f(x: np.ndarray, tau: float, T0: float) -> np.ndarray:
            return first_order(x, tau, T0, T_amb_C)

        (tau, T0), _ = curve_fit(f, t, T, p0=[tau0, T[0]], bounds=([1e-6, -np.inf], [1e4, np.inf]))
        T_inf = float(T_amb_C)
    else:
        (tau, T0, T_inf), _ = curve_fit(first_order, t, T, p0=[tau0, T[0], T.max() + 1.0],
                                         bounds=([1e-6, -np.inf, -np.inf], [1e4, np.inf, np.inf]))
    model = first_order(t, tau, T0, T_inf)
    rmse, r2 = _fit_quality(T, model)
    return FitResult(float(tau), float(T_inf), float(T0), rmse, r2, len(t))


def warming_segment(t_h: np.ndarray, T_C: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """``(t from the minimum, T, time of the minimum)``.

    ASSUMPTION: the warming segment runs from the minimum of the curve to its end; this drops a
    pull-down that precedes the power-off (``MP25-F2-noPCM``).
    """
    i = int(np.argmin(T_C))
    return t_h[i:] - t_h[i], T_C[i:], float(t_h[i])


def is_warming(T_C: np.ndarray, tol_C: float = WARMING_TOL_C) -> bool:
    """True if ``T_C`` never falls more than ``tol_C`` below its running maximum.

    ASSUMPTION: ``WARMING_TOL_C`` = 1 degC covers digitisation noise; thermostat cycling
    (several degC drops) fails the test.
    """
    return bool(np.all(np.maximum.accumulate(T_C) - T_C <= tol_C))


# =============== bench scale: room + PCM fit ===============
def pcm_curve(t_h: np.ndarray, T0_C: float, tau_h: float, C_J_per_K: float, hp_W_per_K: float,
              T_amb_C: float, m_pcm_kg: float, *, t_melt_C: float = SafeTimeConfig.t_melt,
              lf_J_per_kg: float = SafeTimeConfig.lf, levels: np.ndarray | None = None,
              sim_dt_s: float = PCM_SIM_DT_S) -> np.ndarray:
    """Room temperature of the safe-time room + PCM model at times ``t_h``.

    :func:`coldroom.safetime.forward_time` gives the time at which the room reaches a level;
    it is called for each temperature level (``levels``, default ``PCM_LEVELS`` levels between
    ``T0_C`` and ``T_amb_C``) and the curve is the linear interpolation of those crossing times.
    The model is monotonic (room starts below ambient), so the inversion is exact at the levels.
    Beyond the last level reached within the horizon the curve stays at that level.
    ASSUMPTION (``forward_time``): the PCM is fully frozen at its melting point at t = 0.

    Cost: one ``forward_time`` integration per level, each up to the horizon
    ``1.2 max(t_h)`` in steps of ``sim_dt_s``, i.e. about ``len(levels) * 1.2 max(t_h) * 3600 /
    sim_dt_s`` Python loop steps per call (about 4e4 for a 6 h curve with the defaults). A fit
    calls it some 30-60 times, about 0.5 s per curve; reduce ``sim_dt_s`` only with care.
    """
    t = np.asarray(t_h, float)
    if levels is None:
        levels = np.linspace(T0_C, T_amb_C, PCM_LEVELS + 2)[1:-1]
    cfg = SafeTimeConfig(C=C_J_per_K, t_melt=t_melt_C, lf=lf_J_per_kg, sim_dt=sim_dt_s,
                         max_sim_h=1.2 * float(t.max()) + sim_dt_s / 3600.0)
    t_lv, T_lv = [0.0], [T0_C]
    for level in np.sort(levels):
        if level <= T0_C:
            continue
        x = forward_time(T0_C, tau_h * 3600.0, T_amb_C, dataclasses.replace(cfg, t_lim=float(level)),
                         m_pcm_kg, hp_W_per_K)
        if not np.isfinite(x):
            break
        t_lv.append(x / 3600.0)
        T_lv.append(float(level))
    return np.interp(t, np.array(t_lv), np.array(T_lv))


def fit_pcm(t_h: np.ndarray, T_C: np.ndarray, T_amb_C: float, m_pcm_kg: float, *,
            t_melt_C: float = SafeTimeConfig.t_melt, lf_J_per_kg: float = SafeTimeConfig.lf) -> dict:
    """Fit the room + PCM model (:func:`pcm_curve`) to a warming curve with a PCM of known mass.

    Fitted: ``tau = C/UA`` (reported also as ``UA/C``), the capacity ``C``, the air-PCM
    conductance ``hp`` and ``T0``; least squares on the temperature residuals (scipy
    ``least_squares``, positive parameters in log space). The latent store ``m lf`` fixes the
    absolute scale, so ``C``, ``UA`` and ``hp`` are separately identifiable when the curve
    shows the melting phase.

    Returns:
        Keys ``tau_h, ua_over_c_per_h, UA_W_per_K, C_J_per_K, hp_W_per_K, T0_C, rmse_C, r2, n``.
    """
    t, T = np.asarray(t_h, float), np.asarray(T_C, float)
    levels = np.linspace(T.min(), T.max(), PCM_LEVELS)
    tau0 = fit_warming(t, T, T_amb_C).tau_h
    # Start: C such that the latent store equals C times the ambient-to-melt span, hp = UA.
    C0 = m_pcm_kg * lf_J_per_kg / max(T_amb_C - t_melt_C, 1.0)

    def model(p: np.ndarray) -> np.ndarray:
        tau, C, hp = np.exp(p[:3])
        return pcm_curve(t, p[3], tau, C, hp, T_amb_C, m_pcm_kg, t_melt_C=t_melt_C,
                         lf_J_per_kg=lf_J_per_kg, levels=levels)

    p0 = np.array([np.log(tau0), np.log(C0), np.log(C0 / (tau0 * 3600.0)), T[0]])
    res = least_squares(lambda p: model(p) - T, p0, diff_step=1e-3)
    tau, C, hp = (float(v) for v in np.exp(res.x[:3]))
    rmse, r2 = _fit_quality(T, model(res.x))
    return dict(tau_h=tau, ua_over_c_per_h=1.0 / tau, UA_W_per_K=C / (tau * 3600.0), C_J_per_K=C,
                hp_W_per_K=hp, T0_C=float(res.x[3]), rmse_C=rmse, r2=r2, n=len(t))


def pcm_properties(pcm_type: str, pcm_amount: str) -> tuple[float, float, float] | str:
    """``(mass kg, melting point degC, latent heat J/kg)`` from the dataset text, or the reason why not.

    ASSUMPTION: ``PCM_KG_PER_L`` kg per litre of aqueous PCM. The melting point and latent heat
    must both be written in ``pcm_type`` (for example "water (melts 0 C, 333 kJ/kg)").
    """
    melt = re.search(r"melts\s+(-?\d+(?:\.\d+)?)\s*C", str(pcm_type))
    lf = re.search(r"(\d+(?:\.\d+)?)\s*kJ/kg", str(pcm_type))
    vol = re.match(r"\s*(\d+(?:\.\d+)?)\s*mL\b", str(pcm_amount))
    if not vol:
        return f"PCM amount '{pcm_amount}'"
    if not melt or not lf:
        return "melting point or latent heat not given in the dataset"
    return float(vol.group(1)) / 1000.0 * PCM_KG_PER_L, float(melt.group(1)), float(lf.group(1)) * 1e3


def bench_validation(ds: pd.DataFrame, ref_map: pd.DataFrame | None = None) -> pd.DataFrame:
    """Fit every type B / C curve; one row per curve with fit parameters, RMSE, R2 and source.

    ``ref_ieee`` is Group 3's numbering; ``final_ref`` is the merged numbering of ``ref_map``
    (default ``data/literature/ref_map.csv``).

    ``fitted`` is False (fit columns NaN) when the curve is not a warming curve
    (:func:`is_warming`). ``pcm_fitted`` is True when the room + PCM model was also fitted
    (type C with mass, melting point and latent heat known); ``pcm_note`` says why not otherwise.
    """
    ref_map = load_ref_map() if ref_map is None else ref_map
    rows = []
    for cid in curve_ids(ds, ("B", "C")):
        first = ds[ds.curve_id == cid].iloc[0]
        t_all, T_all = curve(ds, cid)
        t, T, t_start = warming_segment(t_all, T_all)
        amb = float(first.ambient_C) if pd.notna(first.ambient_C) else None
        row = dict(curve_id=cid, data_type=first.data_type, case=first.case, ambient_C=amb,
                   t_start_h=t_start, fitted=False, note="", n=len(t), tau_h=np.nan, T0_C=np.nan,
                   T_inf_C=np.nan, rmse_C=np.nan, r2=np.nan, pcm_fitted=False, pcm_note="",
                   pcm_m_kg=np.nan, pcm_T0_C=np.nan, pcm_tau_h=np.nan, pcm_C_J_per_K=np.nan, pcm_UA_W_per_K=np.nan,
                   pcm_hp_W_per_K=np.nan, pcm_rmse_C=np.nan, pcm_r2=np.nan,
                   source_short=first.source_short, ref_ieee=first.ref_ieee,
                   final_ref=to_final_ref(first.ref_ieee, ref_map, "group3_ref"),
                   where_in_source=first.where_in_source, status=first.status, link=first.link)
        if not is_warming(T):
            row["note"] = "not a warming curve (drops more than the noise tolerance: thermostat cycling)"
            rows.append(row)
            continue
        fit = fit_warming(t, T, amb)
        row.update(fitted=True, tau_h=fit.tau_h, T0_C=fit.T0_C, T_inf_C=fit.T_inf_C,
                   rmse_C=fit.rmse_C, r2=fit.r2,
                   note="" if amb is not None else "ambient not reported: T_inf fitted")
        if first.data_type == "C":
            props = pcm_properties(first.pcm_type, first.pcm_amount)
            if isinstance(props, str):
                row["pcm_note"] = f"PCM model not fitted: {props}"
            elif amb is None:
                row["pcm_note"] = "PCM model not fitted: ambient not reported"
            else:
                m, t_melt, lf = props
                p = fit_pcm(t, T, amb, m, t_melt_C=t_melt, lf_J_per_kg=lf)
                row.update(pcm_fitted=True, pcm_m_kg=m, pcm_T0_C=p["T0_C"], pcm_tau_h=p["tau_h"],
                           pcm_C_J_per_K=p["C_J_per_K"], pcm_UA_W_per_K=p["UA_W_per_K"], pcm_hp_W_per_K=p["hp_W_per_K"],
                           pcm_rmse_C=p["rmse_C"], pcm_r2=p["r2"])
        rows.append(row)
    return pd.DataFrame(rows)


# =============== room scale ===============
def twin_quantities(room: RoomParams, faults: FaultParams = FAULTS, limits: Limits = LIMITS,
                    v2: V2Params = V2_PARAMS, pcm: PCMParams = PCM) -> dict[str, float]:
    """Twin values named by the ``twin_key`` column of ``walkin_ranges.csv``.

    ``time_3_to_8C_h`` is the no-PCM safe time of :func:`coldroom.safetime.forward_time` from the
    set point to ``limits.T_high`` at ``room.T_out`` (closed form ``tau ln(...)``).
    """
    tau_s = room.C / room.UA
    cfg = SafeTimeConfig(t_lim=limits.T_high, C=room.C)
    return {
        "UA_W_per_K": room.UA,
        "Qc_W": room.Qc,
        "I_on_A": room.I_ON,
        "time_3_to_8C_h": forward_time(room.T_set, tau_s, room.T_out, cfg, 0.0, 0.0) / 3600.0,
        "duty": theory_cycle(room)["duty"],
        "door_W": faults.door_q,
        "pcm_kg_max": max(pcm.cases.values()),
        "foul_capacity_loss_pct": 100.0 * faults.foul_loss,
        "foul_dtcond_K": faults.foul_dtcond,
        # cap of the leak ramp (fraction of Qc lost); the loss reached in a run grows with run time
        "leak_loss_cap_pct": 100.0 * faults.leak_max,
        "T_alarm_C": limits.T_high,
        "T_set_upper_C": room.T_set + room.band,
        "T_out_C": room.T_out,
        "T_out_v2_mean_C": v2.T_out_mean,
        "sensor_step_C": v2.ds18b20_step,
        "V_supply_V": v2.V_supply,
    }


def _verdict(kind: str, value: float, low: float, high: float) -> str:
    """Comparison of a twin value with a published range (``range``) or maximum (``limit_max``).

    ASSUMPTION: a single published value (``low == high``) has no spread, so the twin value is
    "comparable" when within ``POINT_TOL`` (20 %) of it, else below / above.
    """
    if kind == "not_found":
        return "not found"
    if kind == "reference_only" or not np.isfinite(value):
        return "not modelled"
    if kind == "limit_max":
        return "meets" if value <= high else "exceeds"
    if low == high and abs(value - low) <= POINT_TOL * abs(low):
        return "comparable"
    if value < low:
        return "below"
    return "above" if value > high else "within"


def room_checks(room: RoomParams, research: pd.DataFrame, faults: FaultParams = FAULTS,
                limits: Limits = LIMITS, v2: V2Params = V2_PARAMS, pcm: PCMParams = PCM) -> pd.DataFrame:
    """Twin values against the published ranges of ``walkin_ranges.csv``.

    Args:
        room: twin room parameters (``config.ROOM``).
        research: ``walkin_ranges.csv`` (columns ``check_id, quantity, twin_key, kind, low, high,
            unit, ...`` with the reference of every row).
        faults, limits, v2, pcm: the other twin parameter sets used by some rows.

    Returns:
        ``research`` with ``twin_value`` and ``verdict`` (within / below / above for ranges,
        comparable / below / above for single published values,
        meets / exceeds for maximum limits, "not found" when no published value exists,
        "not modelled" when the twin has no counterpart).
    """
    q = twin_quantities(room, faults, limits, v2, pcm)
    out = research.copy()
    out["twin_value"] = [q[k] if isinstance(k, str) and k else np.nan for k in out.twin_key]
    out["verdict"] = [_verdict(k, v, lo, hi) for k, v, lo, hi in
                      zip(out.kind, out.twin_value, out.low, out.high)]
    return out


def main() -> None:
    """Regenerate the curve files and print the bench and room tables."""
    build_literature()
    ds, ref_map = load_dataset(LIT_DIR / "groupe3_dataset.csv"), load_ref_map()
    with pd.option_context("display.width", 200, "display.max_columns", 40):
        bench = bench_validation(ds, ref_map)
        bench["source"] = [cite(r, ref_map) for r in bench.final_ref]
        print(bench.drop(columns=["link", "where_in_source", "case", "source_short", "ref_ieee",
                                  "final_ref"]).round(4).to_string())
        rc = room_checks(ROOM, pd.read_csv(LIT_DIR / "walkin_ranges.csv"))
        rc["source"] = [cite(r, ref_map) for r in rc.final_ref]
        print(rc[["check_id", "twin_value", "low", "high", "unit", "verdict", "source"]].to_string())


if __name__ == "__main__":
    main()
