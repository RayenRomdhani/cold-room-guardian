"""Regenerate every figure, table and headline number of the report and the pitch.

Run from anywhere::

    python scripts/run_all.py            # full run (several minutes)
    python scripts/run_all.py --quick    # CI run: 3 seeds, short blocks

Outputs:

* ``results/``: ``fig1``-``fig9`` (PNG), ``table_*.csv`` and ``key_numbers.json`` (every number
  the report and the slides quote, with its unit, meaning and source table);
* ``data/generated/``: v2 twin recordings of every scenario and PCM case in the common CSV format
  (dashboard and live demo; ground-truth columns after the common ones).

Every number comes from :mod:`coldroom`; this script only runs the studies, formats and plots.
Headline = twin v2 with default features; v1 (the team's model) is a comparison row. Headline
safe time = the FOOD (product node) reaching 8 degC with the ambient probe; 4 degC and the 25 degC
fallback ambient are sensitivity rows. Headline false alarms are counted on a fresh normal block
(``ReportConfig.fa_test_seed``) never inspected before.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import textwrap
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Patch  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from coldroom import (detection, evaluation, impact, plotstyle, product, restart,  # noqa: E402
                      twin_v2, validation)
from coldroom import twin as twin_v1  # noqa: E402
from coldroom.config import (DETECTION_TWIN, EVALUATION, FAULTS, LIMITS, OKABE_ITO, PCM, REPORT,  # noqa: E402
                             RESTART, ROOM, SCENARIOS, V2_PARAMS, EvaluationConfig, ReportConfig,
                             TwinFeatures)
from coldroom.features import cycle_features  # noqa: E402
from coldroom.io import write_common  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FAULT_NAMES = detection.KNOWN_FAULTS
CASES = tuple(PCM.cases)
T8, T4 = LIMITS.T_high, LIMITS.T_low
P8, P4 = product.key(T8), product.key(T4)
LABEL = {"normal": "normal", "fouled_condenser": "fouled condenser", "refrigerant_leak": "refrigerant leak",
         "door_open": "door open", "power_cut": "power cut", "no_pcm": "no ice", "pcm_3kg": "3 kg ice",
         "pcm_6kg": "6 kg ice"}
SHORT = {"fouled_condenser": "fouled\ncondenser", "refrigerant_leak": "leak", "door_open": "door\nopen",
         "power_cut": "power\ncut"}
METHOD = {"rules": "rules", "iforest": "Isolation Forest"}
#: Column prefix of each method in the campaign rows (evaluation.detection_campaign).
PRE = {"rules": "rule", "iforest": "iforest"}
#: Table files (key -> file stem); the key-number sources point at them.
TABLES = {k: f"table_{k}" for k in ("key_results", "detection", "safetime", "pcm", "validation", "restart",
                                     "impact", "ablation")}
GOOD = {"within", "comparable", "meets"}
#: Short axis labels of the room checks in fig 7 (check_id of data/literature/walkin_ranges.csv).
ROOM_CHECK_LABEL = {
    "ua_iir_example": "UA, walk-in example", "qc_walkin_examples": "Qc, walk-in rooms",
    "qc_half_hp_compressor": "Qc, 1/2 hp compressors", "i_run_half_hp_compressor": "compressor running current",
    "time_to_8C_cabinets": "time 3 to 8 °C, cabinets", "autonomy_empty_walkin": "autonomy, empty walk-in",
    "fouling_capacity_loss": "fouling: capacity loss", "fouling_tcond_rise": "fouling: T_cond rise",
    "undercharge_capacity_loss": "leak: capacity loss (cap)", "ambient_tunis_august_range": "ambient, Tunis August",
    "ambient_tunis_august_mean": "ambient mean (v2), Tunis", "ds18b20_resolution": "DS18B20 resolution",
    "supply_voltage": "supply voltage"}


# =============== settings ===============
@dataclass(frozen=True)
class Settings:
    """Sizes of one run (full or ``--quick``)."""

    quick: bool
    n_seeds: int
    onsets_h: tuple[float, ...]
    offsets_min: tuple[int, ...]
    ecfg: EvaluationConfig
    ablation_variants: tuple[str, ...]
    ablation_seeds: int

    @property
    def v1(self) -> bool:
        """True when the team's v1 twin is run as comparison row (full run)."""
        return "v1" in self.ablation_variants


def settings(quick: bool, cfg: ReportConfig = REPORT) -> Settings:
    """Full run, or the CI run (fewer seeds, shorter fresh normal block, two cut offsets)."""
    ecfg = replace(EVALUATION, test_seed=cfg.fa_test_seed)
    if quick:
        return Settings(True, cfg.quick_seeds, cfg.quick_onsets_h, cfg.quick_offsets_min,
                        replace(ecfg, n_test=cfg.quick_n_test, test_h=cfg.quick_test_h),
                        cfg.quick_ablation_variants, cfg.quick_ablation_seeds)
    return Settings(False, cfg.n_seeds, cfg.onsets_h, cfg.offsets_min, ecfg,
                    tuple(evaluation.ablation_variants()), cfg.ablation_seeds)


# =============== small helpers ===============
def _num(x: object) -> object:
    """JSON-safe number (NaN / inf -> None, numpy -> Python, floats rounded to 4 decimals)."""
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return None if not math.isfinite(float(x)) else round(float(x), 4)
    return x


def count_label(k: int, n: int) -> str:
    """Detection count of the report and the figures, e.g. ``19/20`` (one formatter everywhere)."""
    return f"{k}/{n}"


def covered_label(coverage: float, n: int) -> str:
    """Band coverage as a count, e.g. ``11/16`` (``n/a`` when no cut was valid)."""
    return count_label(round(coverage * n), n) if n and math.isfinite(coverage) else "n/a"


def onset_label(onset_h: float) -> str:
    """Clock time of a fault onset given in hours from midnight of day 1, e.g. 24 -> ``00:00``."""
    return f"{int(onset_h) % 24:02d}:00"


def fa_label(k: int, ub: float) -> str:
    """False-alarm text of the report, e.g. ``0 (≤0.30 / 7 d)``."""
    return f"{k} (≤{ub:.2f} / 7 d)"


def cite_refs(text: object, ref_map: pd.DataFrame, column: str = "final_ref") -> str:
    """``source_short year [final_ref]`` of every ``[n]`` in ``text`` (``column`` numbering)."""
    refs = ",".join(dict.fromkeys(validation.split_refs(text)))    # each reference once, in order
    if column != "final_ref":
        refs = validation.to_final_ref(refs, ref_map, column)
    return validation.cite(refs, ref_map)


class KeyNumbers(dict):
    """Flat dict ``key -> {value, unit, description, source}`` written to ``key_numbers.json``."""

    def put(self, key: str, value: object, unit: str, description: str, source: str) -> None:
        """Add one headline number (``source`` = table file or study that produced it)."""
        self[key] = dict(value=_num(value), unit=unit, description=description, source=source)


def write_table(df: pd.DataFrame, out: Path, key: str) -> Path:
    """Write a result table as ``out/table_<key>.csv`` (common-format writer, LF, 6 significant digits)."""
    path = out / f"{TABLES[key]}.csv"
    write_common(df, path, float_format="%.6g")
    return path


def write_json(data: Mapping, path: Path) -> Path:
    """Write ``data`` as UTF-8 JSON with LF line ends."""
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return path


def src(key: str, how: str) -> str:
    """Source text of a key number: script, table file and the function that computed it."""
    return f"scripts/run_all.py -> results/{TABLES[key]}.csv ({how})"


# =============== studies ===============
def scenario_files(gen: Path, ecfg: EvaluationConfig, cfg: ReportConfig = REPORT) -> dict[str, pd.DataFrame]:
    """v2 recordings of every scenario and PCM case, written to ``gen`` in the common format.

    Scenarios: :func:`coldroom.twin_v2.simulate` defaults (48 h, onset 12 h, 3 h cut), seed
    ``cfg.scenario_seed``. PCM cases: the runs of :func:`coldroom.evaluation.pcm_table` (24 h,
    4 h cut at 12 h, seed ``ecfg.pcm_seed``).
    """
    gen.mkdir(parents=True, exist_ok=True)
    frames = {s: twin_v2.simulate(s, seed=cfg.scenario_seed) for s in SCENARIOS}
    for name, m in PCM.cases.items():
        frames[name] = evaluation.simulate_runs("v2", "power_cut", 1, ecfg.pcm_seed, pcm_kg=m, hours=PCM.duration_h,
                                                onset_h=PCM.onset_h, cut_h=PCM.cut_h)[0]
    for name, f in frames.items():
        write_common(f, gen / f"{name}.csv")
    return frames


def detection_study(s: Settings) -> dict:
    """Headline v2 campaign (rules with DETECTION_TWIN, Isolation Forest) and, in the full run, the v1
    comparison campaign (v1 thresholds calibrated on v1 normal runs)."""
    out = {"v2": evaluation.detection_campaign(s.n_seeds, s.onsets_h, cfg=DETECTION_TWIN, ecfg=s.ecfg),
           "v2_leak_window": evaluation.detection_campaign(s.n_seeds, s.onsets_h, cfg=DETECTION_TWIN, ecfg=s.ecfg,
                                                           window_h=REPORT.leak_window_h,
                                                           faults=["refrigerant_leak"])}
    if s.v1:
        out["v1"] = evaluation.detection_campaign(s.ablation_seeds, s.onsets_h, twin="v1", ecfg=s.ecfg)
    return dict(out, summary={twin: evaluation.campaign_summary(df) for twin, df in out.items()})


def safetime_study(s: Settings) -> dict:
    """Safe-time sweeps: headline (v2, ambient probe), fallback ambient (25 degC), v1 comparison (full run)."""
    sw, stats = evaluation.safetime_on_twin(s.offsets_min, ecfg=s.ecfg)
    margins = stats.xs("product", level="target")[["margin_lo_min", "margin_hi_min"]]
    sw_fb, stats_fb = evaluation.safetime_on_twin(s.offsets_min, ambient="fallback", margins=margins, ecfg=s.ecfg)
    out = dict(sw=sw, stats=stats, sw_fb=sw_fb, stats_fb=stats_fb,
               gain8=evaluation.pcm_gain_table(sw, T8), gain4=evaluation.pcm_gain_table(sw, T4),
               pcm=evaluation.pcm_table(ecfg=s.ecfg), tau_h=evaluation.history_tau(ecfg=s.ecfg)["tau"] / 3600.0)
    if s.v1:
        out["sw_v1"], out["stats_v1"] = evaluation.safetime_on_twin(s.offsets_min, twin="v1", ecfg=s.ecfg)
    return out


def validation_study() -> dict:
    """Bench fits of the literature curves and room checks, each row with its citation."""
    ref_map = validation.load_ref_map()
    ds = validation.load_dataset(validation.LIT_DIR / "groupe3_dataset.csv")
    bench = validation.bench_validation(ds, ref_map)
    bench["citation"] = [cite_refs(r, ref_map) for r in bench.final_ref]
    rooms = validation.room_checks(ROOM, pd.read_csv(validation.LIT_DIR / "walkin_ranges.csv"))
    rooms["citation"] = [cite_refs(r, ref_map) for r in rooms.final_ref]
    return dict(ds=ds, bench=bench, rooms=rooms, ref_map=ref_map)


def add_v2_room_values(val: dict, frames: Mapping[str, pd.DataFrame], st: dict) -> None:
    """Add the headline v2 twin's value to the room checks where it differs from the v1 room
    parameters: running current (mean while ON, normal scenario run) and the true AIR time to 8 C
    after a cut without ice (mean of the safe-time sweep). Other rows: NaN (same parameter in v2)."""
    normal = frames["normal"]
    no_ice = st["sw"][st["sw"].case == CASES[0]]
    v2 = {"I_on_A": (float(normal.current_A[normal.compressor_on == 1].mean()),
                     "v2 normal run: mean compressor current while ON (COP model, Tunis August ambient)"),
          "time_3_to_8C_h": (float(no_ice.air_8C_true_min.mean()) / 60.0,
                             f"v2 sweep: true air time to 8 C, no ice, mean of {len(no_ice)} cuts")}
    rooms = val["rooms"]
    rooms["twin_v2_value"] = [v2.get(key, (np.nan, ""))[0] for key in rooms.twin_key]
    rooms["twin_v2_basis"] = [v2.get(key, (np.nan, ""))[1] for key in rooms.twin_key]


def restart_study() -> dict:
    """Restart summary and the total-current traces of the three strategies."""
    summary, traces = restart.restart_study()
    return dict(summary=summary, traces=traces)


def impact_study() -> dict:
    """Annual impact of both scenarios and its sensitivity."""
    return dict(table=impact.annual_impact(), sens=impact.sensitivity())


def cycle_check(cfg: ReportConfig = REPORT) -> dict:
    """v1 normal cycle (median ON / OFF time and duty over 24 h) against the analytic theory."""
    theory = twin_v1.theory_cycle(ROOM)
    v1 = twin_v1.simulate("normal", hours=24.0, seed=cfg.scenario_seed)
    cyc = cycle_features(detection.load(v1, DETECTION_TWIN))
    return dict(frame=v1, t_on_min=float(cyc.t_on_min.median()), t_off_min=float(cyc.t_off_min.median()),
                duty=float(cyc.duty.median()), theory_t_on_min=theory["t_on_s"] / 60,
                theory_t_off_min=theory["t_off_s"] / 60, theory_duty=theory["duty"], n_cycles=len(cyc))


# =============== tables ===============
def _onsets(df: pd.DataFrame) -> str:
    """Onset clock times of campaign rows, e.g. ``12:00 + 00:00``."""
    return " + ".join(onset_label(o) for o in dict.fromkeys(df.onset_h))


def _detection_blocks(det: dict, s: Settings) -> list[tuple[str, str, str, pd.DataFrame]]:
    """(role, twin, onset label, campaign rows): v2 headline over all onsets and per onset, the
    48 h leak-window sensitivity per onset, and the v1 comparison."""
    blocks = []
    for key, role in (("v2", "headline (36 h window)"),
                      ("v2_leak_window", f"sensitivity: {REPORT.leak_window_h:g} h window, leak only")):
        df = det[key]
        if key == "v2":
            blocks.append((role + ", all onsets", "v2", _onsets(df), df))
        blocks += [(role + ", per onset", "v2", onset_label(o), df[df.onset_h == o]) for o in dict.fromkeys(df.onset_h)]
    if "v1" in det:
        v1 = det["v1"]
        blocks.append((f"comparison: team's v1 model, {s.ablation_seeds} seed(s) x onsets {_onsets(v1)}", "v1",
                       _onsets(v1), v1))
    return blocks


def detection_table(det: dict, s: Settings) -> pd.DataFrame:
    """Per block (role, twin, onset), fault and method: detected count, rate, delays, capacity lost at
    leak detection, false alarms (count, per 7 d, 95 % bound), cross-firing."""
    parts = []
    for role, twin, onset, df in _detection_blocks(det, s):
        summ = evaluation.campaign_summary(df).reset_index()
        counts = {"rules": int(df.test_rule_episodes.iloc[0]), "iforest": int(df.test_if_episodes.iloc[0])}
        summ.insert(0, "onset", onset)
        summ.insert(0, "twin", twin)
        summ.insert(0, "role", role)
        summ.insert(5, "detected", [count_label(int(df[df.fault == f][f"{PRE[m]}_detected"].sum()),
                                                int((df.fault == f).sum()))
                                    for f, m in zip(summ.fault, summ.method)])
        summ["leak_loss_at_detection_median_pct"] = [
            100 * df[df.fault == f].leak_loss_at_detection.dropna().median()
            if (f, m) == ("refrigerant_leak", "rules") and df[df.fault == f].rule_detected.any() else np.nan
            for f, m in zip(summ.fault, summ.method)]
        summ["false_alarms_test"] = summ.method.map(counts)
        summ["test_days"] = float(df.test_days.iloc[0])
        summ["false_alarms_label"] = [fa_label(k, ub) for k, ub in zip(summ.false_alarms_test,
                                                                       summ.false_per_7d_test_ub95)]
        summ["false_door_runs"] = [int(df[df.fault == f].false_door_after.sum()) if m == "rules" else np.nan
                                   for f, m in zip(summ.fault, summ.method)]
        summ["false_alarms_pre_onset"] = [int(df[df.fault == f][f"{PRE[m]}_false_before"].sum())
                                          for f, m in zip(summ.fault, summ.method)]
        summ["detection_window"] = f"{df.window_h.iloc[0]:g} h after onset"
        summ["note"] = np.where(summ.method == "iforest",
                                "held-out false alarms are in-sample (forest threshold set on that block)", "")
        parts.append(summ)
    return pd.concat(parts, ignore_index=True)


def safetime_table(st: dict) -> pd.DataFrame:
    """Error statistics of every safe-time estimate against the twin truth, with the role of each row."""
    parts = []
    rows = [("v2", "probe", st["stats"]), ("v2", "fallback 25 C", st["stats_fb"])]
    for twin, ambient, stats in rows + ([("v1", "probe", st["stats_v1"])] if "stats_v1" in st else []):
        t = stats.reset_index()
        t.insert(0, "ambient", ambient)
        t.insert(0, "twin", twin)
        role = []
        for target, lim in zip(t.target, t.limit_C):
            if twin == "v1":
                role.append(f"comparison (team's v1 model, lumped room), {st['sw_v1'].offset_min.nunique()} cuts "
                            "per case, same offsets as v2")
            elif target == "air":
                role.append("legacy air estimate Mc (comparison)")
            elif ambient != "probe":
                role.append("sensitivity: no ambient probe, T_out = 25 C assumed")
            else:
                role.append("headline" if lim == T8 else "sensitivity: 4 C limit")
        t.insert(0, "role", role)
        parts.append(t)
    out = pd.concat(parts, ignore_index=True)
    out["note"] = ("error = estimate - truth (positive = optimistic); band coverage on separate cuts; "
                   "air/product split, h_ap and UA_pcm are ASSUMPTIONS (config.V2Params, SafeTimeConfig)")
    return out


def pcm_table(st: dict) -> pd.DataFrame:
    """Headline PCM gain on the food (sweep, mean +- sd) plus the single-run legacy PCM metrics."""
    g8, g4 = st["gain8"].add_prefix("food_8C_"), st["gain4"].add_prefix("food_4C_")
    one = st["pcm"].set_index("case")[["pcm_kg", "safe_time_8C_min", "product_safe_time_8C_min", "full_melt_min",
                                       "T_end_of_cut", "recovery_h", "T_pcm_at_cut", "melt_frac_at_cut",
                                       "Mc_8C_min", "Mc_8C_err_min", "mc_note"]].add_prefix("single_run_")
    out = pd.concat([g8, g4, one], axis=1).rename_axis("case").reset_index()
    out.insert(1, "pcm_kg", [PCM.cases[c] for c in out.case])
    out = out.drop(columns="single_run_pcm_kg")
    off = st["sw"].offset_min
    out["note"] = (f"food_*: true product time over {int(st['gain8'].n.iloc[0])} cuts starting "
                   f"{off.min()}-{off.max()} min after {EVALUATION.safetime_onset_h:g} h, "
                   f"{EVALUATION.safetime_cut_h:g} h long, "
                   f"gain = mean difference to no ice; single_run_*: legacy step-3 cut ({PCM.cut_h:g} h at "
                   f"{PCM.onset_h:g} h, one seed). "
                   "Ice-air conductance h_per_kg is an ASSUMPTION (config.PCMParams)")
    return out


def validation_table(val: dict) -> pd.DataFrame:
    """Bench fits (one row per literature curve) and room checks (one row per published value)."""
    b = val["bench"]
    bench = pd.DataFrame(dict(
        scale="bench", item=b.curve_id, quantity="warming curve, first-order fit (type " + b.data_type + ")",
        value=b.tau_h, low=np.nan, high=np.nan, unit="h (tau)", rmse_C=b.rmse_C, r2=b.r2,
        pcm_model_rmse_C=b.pcm_rmse_C, pcm_model_r2=b.pcm_r2,
        verdict=np.where(b.fitted, "fitted", "not fitted"), citation=b.citation,
        note=(b.note.fillna("") + " " + b.pcm_note.fillna("")).str.strip()))
    r = val["rooms"]
    rooms = pd.DataFrame(dict(
        scale="room", item=r.check_id, quantity=r.quantity, value=r.twin_value, low=r.low, high=r.high,
        unit=r.unit, rmse_C=np.nan, r2=np.nan, pcm_model_rmse_C=np.nan, pcm_model_r2=np.nan,
        verdict=r.verdict, citation=r.citation, twin_v2_value=r.twin_v2_value, twin_v2_basis=r.twin_v2_basis,
        note="value = team's v1 room parameters (config.RoomParams) vs published value; twin_v2_value = "
             "headline v2 twin where it differs"))
    return pd.concat([bench, rooms], ignore_index=True)


def restart_table(rs: dict, ref_map: pd.DataFrame) -> pd.DataFrame:
    """Peaks, later (post-defrost) peaks and recovery of each restart strategy, with the inputs."""
    s = rs["summary"]
    danfoss, bu = cite_refs("[23],[24]", ref_map), cite_refs("[25]", ref_map)
    twin = "v2 twin, coldroom.restart.restart_summary"
    rows = [
        ("simultaneous", "peak current at restart", s["peak_A_simultaneous"], "A", twin),
        ("staggered", "peak current at restart", s["peak_A_staggered"], "A", twin),
        ("staggered + defrost offsets", "peak current at restart", s["peak_A_staggered_defrost"], "A", twin),
        ("staggered", "peak reduction vs simultaneous", s["peak_reduction_pct"], "%", twin),
        ("simultaneous", "later peak (end of synchronised defrost)", s["peak_A_later_simultaneous"], "A", twin),
        ("staggered", "later peak (end of synchronised defrost)", s["peak_A_later_staggered"], "A", twin),
        ("staggered + defrost offsets", "later peak", s["peak_A_later_staggered_defrost"], "A", twin),
        ("simultaneous", "recovery to <= 4 C (all rooms)", s["recovery_h_simultaneous"], "h", twin),
        ("staggered", "recovery to <= 4 C (all rooms)", s["recovery_h"], "h", twin),
        ("staggered + defrost offsets", "recovery to <= 4 C (all rooms)", s["recovery_h_staggered_defrost"], "h",
         twin),
        ("simultaneous", "max air temperature", s["max_T_room_simultaneous"], "C", twin),
        ("staggered", "max air temperature", s["max_T_room"], "C", twin),
        ("simultaneous", "restore demand ratio (first hour / before cut)", s["restore_demand_ratio"], "-",
         f"{twin}; published range {RESTART.restore_ratio_range[0]}-{RESTART.restore_ratio_range[1]} "
         f"(residential, plausibility check only): {bu}"),
        ("input", "rooms on the same supply", s["n_rooms"], "-", "ASSUMPTION: small food SME (config.RestartParams)"),
        ("input", "delay between compressor starts", s["delay_s"], "s", "ASSUMPTION (config.RestartParams)"),
        ("input", "inrush factor LRA / running current", s["inrush_factor"], "-",
         f"midpoint of {RESTART.inrush_factor_range[0]}-{RESTART.inrush_factor_range[1]}: {danfoss}"),
        ("input", "inrush duration", s["inrush_s"], "s", "ASSUMPTION (config.RestartParams)"),
        ("input", "running current per compressor at restart", s["I_run_A"], "A", "v2 twin COP model"),
        ("input", "cut length before the restart", RESTART.cut_h, "h", "config.RestartParams"),
        ("input", "defrost offset between rooms", RESTART.defrost_offset_min, "min",
         "ASSUMPTION (config.RestartParams)"),
    ]
    return pd.DataFrame(rows, columns=["strategy", "quantity", "value", "unit", "source"])


def impact_table(imp: dict, ref_map: pd.DataFrame) -> pd.DataFrame:
    """Impact rows of both scenarios with the tariff / CO2 low-high range and the citation."""
    t = imp["table"].copy()
    sens = imp["sens"].set_index(["scenario", "quantity"])
    t["low"] = [sens.low.get((s, q), np.nan) for s, q in zip(t.scenario, t.quantity)]
    t["high"] = [sens.high.get((s, q), np.nan) for s, q in zip(t.scenario, t.quantity)]
    t["range_basis"] = [sens.basis.get((s, q), "") for s, q in zip(t.scenario, t.quantity)]
    extra = imp["sens"][~imp["sens"].set_index(["scenario", "quantity"]).index.isin(
        t.set_index(["scenario", "quantity"]).index)]
    extra = extra.rename(columns={"basis": "range_basis"}).assign(value=np.nan, formula="", source="")
    out = pd.concat([t, extra], ignore_index=True)
    out["citation"] = [cite_refs(f"{s} {b}", ref_map, "research_ref") for s, b in zip(out.source, out.range_basis)]
    return out[["scenario", "quantity", "value", "low", "high", "unit", "formula", "source", "range_basis",
                "citation"]]


def safetime_margins(st: dict, s: Settings) -> dict:
    """Empirical forecast-error margins of the food forecast (``results/safetime_margins.json``).

    ``{case: {"pcm_kg", limit_C: {margin_lo_min, margin_hi_min, coverage, n, covered}}}`` plus
    ``description`` / ``source``. The margins are those ``evaluation.safetime_on_twin`` fitted on the
    separate margin cuts (nothing refitted here); ``coverage`` / ``n`` are measured on the evaluation
    sweep. The live band is ``[forecast - margin_lo_min, forecast + margin_hi_min]``.
    """
    prod = st["stats"].xs("product", level="target")
    out: dict = {
        "description": (f"Empirical margins of the food (product) safe-time forecast, v2 twin, ambient probe. "
                        f"Band = [forecast - margin_lo_min, forecast + margin_hi_min] (minutes). Margins are the "
                        f"{(1 + s.ecfg.margin_coverage) / 2:.2f} quantiles of the forecast errors on separate cuts "
                        f"(seed block {s.ecfg.margin_seed}+, {len(s.offsets_min)} cut offsets per case), target "
                        f"coverage {s.ecfg.margin_coverage:.2f}; coverage and n are measured on the evaluation cuts "
                        f"(seed block {s.ecfg.safetime_seed}+). Coverage below target is reported, not refitted."),
        "source": "scripts/run_all.py (evaluation.safetime_on_twin -> fit_margins, safetime_stats); "
                  f"run mode {'quick' if s.quick else 'full'}",
    }
    for case in CASES:
        entry: dict = {"pcm_kg": PCM.cases[case]}
        for lim in (T8, T4):
            r = prod.loc[(case, lim)]
            n = int(r.n_valid)
            entry[f"{lim:g}"] = dict(margin_lo_min=_num(r.margin_lo_min), margin_hi_min=_num(r.margin_hi_min),
                                     coverage=_num(r.emp_band_coverage), n=n,
                                     covered=covered_label(r.emp_band_coverage, n))
        out[case] = entry
    return out


# =============== key numbers ===============
def detection_numbers(k: KeyNumbers, det: dict, s: Settings) -> None:
    """Detection rate, delay, false alarms and cross-firing of the headline campaign."""
    df, summ = det["v2"], det["summary"]["v2"]
    how = f"evaluation.campaign_summary, v2, {s.n_seeds} seeds x {len(s.onsets_h)} onset(s), DETECTION_TWIN"
    win = float(df.window_h.iloc[0])
    for f in FAULT_NAMES:
        r, i = summ.loc[(f, "rules")], summ.loc[(f, "iforest")]
        g = df[df.fault == f]
        k.put(f"detection_rate_rules_{f}", r.detection_rate, "fraction",
              f"rules: share of {LABEL[f]} runs detected within {win:g} h, onsets {_onsets(g)} pooled "
              f"({count_label(int(g.rule_detected.sum()), len(g))}); quote with the per-onset rows",
              src("detection", how))
        k.put(f"detection_rules_{f}_label", count_label(int(g.rule_detected.sum()), len(g)), "detected/runs",
              f"rules: {LABEL[f]} runs detected / runs within {win:g} h, onsets {_onsets(g)} pooled",
              src("detection", how))
        k.put(f"detection_runs_{f}", len(g), "runs", f"{LABEL[f]} fault runs in the campaign", src("detection", how))
        k.put(f"detection_delay_median_h_rules_{f}", r.median_delay_h, "h",
              f"rules: median delay from {LABEL[f]} onset to the first alarm", src("detection", how))
        k.put(f"detection_delay_p90_h_rules_{f}", r.p90_delay_h, "h",
              f"rules: 90th percentile of the {LABEL[f]} detection delay", src("detection", how))
        k.put(f"detection_rate_iforest_{f}", i.detection_rate, "fraction",
              f"Isolation Forest: share of {LABEL[f]} runs detected", src("detection", how))
        if f != "door_open":
            k.put(f"false_door_open_runs_{f}", int(g.false_door_after.sum()), "runs",
                  f"{LABEL[f]} runs that also raised a false door_open alarm (of {len(g)})", src("detection", how))
        for o, go in g.groupby("onset_h"):
            k.put(f"detection_rate_rules_{f}_onset_{o:g}h", go.rule_detected.mean(), "fraction",
                  f"rules: share of {LABEL[f]} runs detected within {win:g} h when the fault starts at "
                  f"{onset_label(o)} ({count_label(int(go.rule_detected.sum()), len(go))})", src("detection", how))
            k.put(f"detection_rules_{f}_onset_{o:g}h_label", count_label(int(go.rule_detected.sum()), len(go)),
                  "detected/runs", f"rules: {LABEL[f]} runs detected / runs within {win:g} h, onset {onset_label(o)}",
                  src("detection", how))
    leak_note = ("the leak shows only in the hot afternoon: a leak starting at 00:00 is still inside the "
                 "normal summer variability 36 h later")
    for key, w in (("v2", win), ("v2_leak_window", REPORT.leak_window_h)):
        g = det[key][det[key].fault == "refrigerant_leak"]
        tag = "" if key == "v2" else f"_{w:g}h_window"
        role = "headline window" if key == "v2" else "SENSITIVITY row (window lengthened; not the headline)"
        k.put(f"leak_loss_at_detection_median_pct{tag}", 100 * g.leak_loss_at_detection.median(), "%",
              f"refrigerant leak, {w:g} h {role}: median capacity lost (twin truth) when the rules first "
              f"flag the leak, over the {int(g.rule_detected.sum())} detected runs", src("detection", how))
        if key == "v2":
            continue
        for o, go in g.groupby("onset_h"):
            k.put(f"detection_rules_refrigerant_leak_onset_{o:g}h{tag}_label",
                  count_label(int(go.rule_detected.sum()), len(go)), "detected/runs",
                  f"rules: leak runs detected within {w:g} h ({role}), onset {onset_label(o)}; {leak_note}",
                  src("detection", f"evaluation.detection_campaign(window_h={w:g}, faults=[leak]), same seeds"))
    pre_n, pre_days = int(df.rule_false_before.sum()), float(df.pre_onset_days.sum())
    pre_ub = evaluation.rate_upper_95(pre_n, pre_days)
    k.put("false_alarms_rules_pre_onset", pre_n, "alarm episodes",
          f"rules: false alarms before the fault onset, all {len(df)} fault runs ({pre_days:.0f} normal days)",
          src("detection", how))
    k.put("false_alarms_rules_pre_onset_ub95_per_7d", pre_ub, "per 7 days",
          "rules: 95 % upper bound of the false alarm rate before the fault onsets", src("detection", how))
    k.put("false_alarms_rules_pre_onset_label", fa_label(pre_n, pre_ub), "alarms",
          "rules: report wording of the pre-onset false alarms", src("detection", how))
    days = float(df.test_days.iloc[0])
    blk = f"fresh normal block, seeds {s.ecfg.test_seed}+, {s.ecfg.n_test} x {s.ecfg.test_h:g} h"
    for m, col in (("rules", "test_rule_episodes"), ("iforest", "test_if_episodes")):
        n, ub = int(df[col].iloc[0]), evaluation.rate_upper_95(int(df[col].iloc[0]), days)
        k.put(f"false_alarms_{m}_test", n, "alarm episodes", f"{METHOD[m]}: false alarms on the {blk}",
              src("detection", how))
        k.put(f"false_alarms_{m}_test_per_7d", n / days * 7, "per 7 days", f"{METHOD[m]}: false alarm rate, {blk}",
              src("detection", how))
        k.put(f"false_alarms_{m}_test_ub95_per_7d", ub, "per 7 days",
              f"{METHOD[m]}: one-sided 95 % Poisson upper bound of the false alarm rate, {blk}",
              src("detection", "evaluation.rate_upper_95"))
        k.put(f"false_alarms_{m}_test_label", fa_label(n, ub), "alarms", f"{METHOD[m]}: report wording of the count",
              src("detection", how))
    k.put("false_alarms_test_days", days, "days", f"length of the {blk}", src("detection", how))
    first = summ.xs("rules", level="method").iloc[0]
    k.put("false_alarms_rules_holdout_per_7d", first.false_per_7d_holdout, "per 7 days",
          f"rules: false alarm rate on the held-out normal block (seeds {s.ecfg.holdout_seed}+, inspected while "
          "debugging)",
          src("detection", how))
    k.put("false_alarms_iforest_holdout_insample_per_7d",
          summ.xs("iforest", level="method").false_per_7d_holdout_insample.iloc[0], "per 7 days",
          "Isolation Forest on the held-out block: IN-SAMPLE (its threshold is set on that block)",
          src("detection", how))
    if "v1" in det:
        v1 = det["summary"]["v1"].xs("rules", level="method")
        k.put("detection_rate_rules_v1_mean", v1.detection_rate.mean(), "fraction",
              f"team's v1 twin (comparison): rules detection rate over the 4 faults, {s.ablation_seeds} seed(s) "
              f"x onsets {_onsets(det['v1'])}, n = {len(det['v1'])} runs",
              src("detection", "evaluation.campaign_summary, v1, thresholds calibrated on v1 normal runs"))


def safetime_numbers(k: KeyNumbers, st: dict, s: Settings) -> None:
    """Food safe time per PCM case, forecast bias / coverage, fallback-ambient penalty, PCM gain."""
    n = int(st["gain8"].n.iloc[0])
    how = f"evaluation.safetime_on_twin, v2, ambient probe, {n} cut offsets"
    p8 = st["stats"].xs(("product", T8), level=("target", "limit_C"))
    p4 = st["stats"].xs(("product", T4), level=("target", "limit_C"))
    a8 = st["stats"].xs(("air", T8), level=("target", "limit_C"))
    fb8 = st["stats_fb"].xs(("product", T8), level=("target", "limit_C"))
    v1 = st["stats_v1"].xs(("product", T8), level=("target", "limit_C")) if "stats_v1" in st else None
    for c in CASES:
        g8, g4 = st["gain8"].loc[c], st["gain4"].loc[c]
        k.put(f"food_safe_time_8C_{c}_min", g8.mean_min, "min",
              f"{LABEL[c]}: true time until the food reaches 8 C after a cut (mean over {n} cuts)",
              src("pcm", "evaluation.pcm_gain_table"))
        k.put(f"food_safe_time_8C_{c}_sd_min", g8.std_min, "min",
              f"{LABEL[c]}: sd of the food time to 8 C over the cut offsets", src("pcm", "evaluation.pcm_gain_table"))
        k.put(f"food_safe_time_4C_{c}_min", g4.mean_min, "min",
              f"{LABEL[c]}: true time until the food reaches 4 C (sensitivity limit)",
              src("pcm", "evaluation.pcm_gain_table"))
        if c != CASES[0]:
            k.put(f"pcm_gain_8C_{c}_min", g8.gain_mean_min, "min",
                  f"{LABEL[c]}: extra minutes before the food reaches 8 C vs no ice (mean over {n} cuts)",
                  src("pcm", "evaluation.pcm_gain_table"))
            k.put(f"pcm_gain_4C_{c}_min", g4.gain_mean_min, "min",
                  f"{LABEL[c]}: extra minutes before the food reaches 4 C vs no ice",
                  src("pcm", "evaluation.pcm_gain_table"))
        k.put(f"forecast_bias_8C_{c}_min", p8.loc[c, "bias_min"], "min",
              f"{LABEL[c]}: mean error of the food forecast to 8 C (forecast - truth, + = optimistic)",
              src("safetime", how))
        k.put(f"forecast_mae_8C_{c}_min", p8.loc[c, "MAE_min"], "min",
              f"{LABEL[c]}: mean absolute error of the food forecast to 8 C", src("safetime", how))
        k.put(f"forecast_worst_optimistic_8C_{c}_min", p8.loc[c, "worst_optimistic_min"], "min",
              f"{LABEL[c]}: largest optimistic error of the food forecast to 8 C", src("safetime", how))
        k.put(f"forecast_band_coverage_8C_{c}", p8.loc[c, "emp_band_coverage"], "fraction",
              f"{LABEL[c]}: share of true times inside the empirical band (margins fitted on separate cuts, "
              f"target {EVALUATION.margin_coverage:.2f})", src("safetime", how))
        nv = int(p8.loc[c, "n_valid"])
        covered = covered_label(p8.loc[c, "emp_band_coverage"], nv)
        k.put(f"forecast_band_8C_{c}_summary",
              f"band covers {covered} (target {EVALUATION.margin_coverage:.2f}); worst optimistic error "
              f"{p8.loc[c, 'worst_optimistic_min']:.1f} min", "text",
              f"{LABEL[c]}: empirical band coverage of the true food time to 8 C (count) and the largest "
              "optimistic forecast error; margins not refitted", src("safetime", how))
        k.put(f"forecast_margin_lo_8C_{c}_min", p8.loc[c, "margin_lo_min"], "min",
              f"{LABEL[c]}: lower margin of the empirical band (forecast - margin)", src("safetime", how))
        k.put(f"forecast_bias_4C_{c}_min", p4.loc[c, "bias_min"], "min",
              f"{LABEL[c]}: mean error of the food forecast to 4 C", src("safetime", how))
        k.put(f"fallback_ambient_bias_8C_{c}_min", fb8.loc[c, "bias_min"], "min",
              f"{LABEL[c]}: food forecast bias without the ambient probe (T_out = 25 C assumed)",
              src("safetime", how.replace("ambient probe", "fallback ambient")))
        k.put(f"fallback_ambient_penalty_8C_{c}_min", fb8.loc[c, "bias_min"] - p8.loc[c, "bias_min"], "min",
              f"{LABEL[c]}: extra optimism of the food forecast when the ambient probe is missing "
              "(fallback bias - probe bias)", src("safetime", "difference of the two bias rows"))
        k.put(f"air_mc_bias_8C_{c}_min", a8.loc[c, "bias_min"], "min",
              f"{LABEL[c]}: legacy air estimate Mc to 8 C, mean error vs the true air time (comparison)",
              src("safetime", how))
        if v1 is not None:
            k.put(f"v1_forecast_bias_8C_{c}_min", v1.loc[c, "bias_min"], "min",
                  f"{LABEL[c]}: team's v1 twin (lumped room), forecast bias to 8 C (comparison)",
                  src("safetime", "evaluation.safetime_on_twin, v1"))
    k.put("safetime_cuts_per_case", n, "cuts", "cut offsets per PCM case in the safe-time sweep", src("safetime", how))
    k.put("tau_air_h", st["tau_h"], "h", "air-node time constant learned from a normal v2 history (OFF cycles)",
          src("safetime", "evaluation.history_tau"))


def validation_numbers(k: KeyNumbers, val: dict) -> None:
    """Fit-error ranges of the literature curves and the room-check verdict counts."""
    b = val["bench"]
    fit = b[b.fitted]
    nb = fit[fit.data_type == "B"]
    how = "validation.bench_validation on Group 3's digitised curves"
    k.put("bench_curves_fitted", len(fit), "curves", "warming curves fitted with the first-order model (types B and C)",
          src("validation", how))
    k.put("bench_curves_not_fitted", int((~b.fitted).sum()), "curves", "curves left out (not warming curves)",
          src("validation", how))
    k.put("bench_fit_rmse_min_C", fit.rmse_C.min(), "C", "first-order fit: smallest RMSE over all fitted curves",
          src("validation", how))
    k.put("bench_fit_rmse_max_C", fit.rmse_C.max(), "C", "first-order fit: largest RMSE over all fitted curves",
          src("validation", how))
    k.put("bench_fit_rmse_nopcm_min_C", nb.rmse_C.min(), "C", "first-order fit, curves without PCM: smallest RMSE",
          src("validation", how))
    k.put("bench_fit_rmse_nopcm_max_C", nb.rmse_C.max(), "C", "first-order fit, curves without PCM: largest RMSE",
          src("validation", how))
    pc = b[b.pcm_fitted]
    k.put("bench_pcm_model_curves", len(pc), "curves", "PCM curves also fitted with the room + PCM model",
          src("validation", how))
    k.put("bench_pcm_model_rmse_min_C", pc.pcm_rmse_C.min(), "C", "room + PCM model: smallest RMSE",
          src("validation", how))
    k.put("bench_pcm_model_rmse_max_C", pc.pcm_rmse_C.max(), "C", "room + PCM model: largest RMSE",
          src("validation", how))
    k.put("bench_pcm_first_order_rmse_same_curves_max_C", pc.rmse_C.max(), "C",
          "first-order fit on those same PCM curves: largest RMSE (the PCM model fits better)", src("validation", how))
    rooms = val["rooms"]
    how = "validation.room_checks vs data/literature/walkin_ranges.csv"
    for verdict, nv in rooms.verdict.value_counts().items():
        k.put(f"room_checks_{verdict.replace(' ', '_')}", int(nv), "checks",
              f"room-scale checks of the team's v1 room parameters vs published values with verdict '{verdict}'",
              src("validation", how))
    for _, r in rooms[np.isfinite(rooms.twin_v2_value)].iterrows():
        k.put(f"room_check_{r.check_id}_v2_value", r.twin_v2_value, r.unit,
              f"headline v2 twin value for '{r.quantity}' (published {r.low:g}-{r.high:g} {r.unit}, "
              f"{r.citation}); {r.twin_v2_basis}", src("validation", how))


def restart_numbers(k: KeyNumbers, rs: dict) -> None:
    """Restart peaks (restart phase and the later post-defrost peak) and recovery."""
    s = rs["summary"]
    how = f"restart.restart_summary, {s['n_rooms']} rooms, {s['delay_s']:g} s between starts"
    for key, val, unit, desc in (
            ("restart_peak_simultaneous_A", s["peak_A_simultaneous"], "A", "peak total current, simultaneous restart"),
            ("restart_peak_staggered_A", s["peak_A_staggered"], "A", "peak total current, staggered restart"),
            ("restart_peak_reduction_pct", s["peak_reduction_pct"], "%", "peak reduction of the staggered restart"),
            ("restart_peak_later_simultaneous_A", s["peak_A_later_simultaneous"], "A",
             "later peak after power back (all compressors restart at the end of a synchronised defrost)"),
            ("restart_peak_later_staggered_A", s["peak_A_later_staggered"], "A",
             "later peak with a staggered restart but synchronised defrosts"),
            ("restart_peak_staggered_defrost_A", s["peak_A_staggered_defrost"], "A",
             "peak total current, staggered restart and staggered defrosts"),
            ("restart_peak_later_staggered_defrost_A", s["peak_A_later_staggered_defrost"], "A",
             "later peak with staggered restart and staggered defrosts"),
            ("restart_recovery_h_staggered", s["recovery_h"], "h",
             "time until every room is back at <= 4 C (staggered)"),
            ("restart_recovery_h_simultaneous", s["recovery_h_simultaneous"], "h",
             "time until every room is back at <= 4 C (simultaneous)"),
            ("restart_max_air_C", s["max_T_room"], "C", "highest air temperature of the 4 rooms (staggered)"),
            ("restart_demand_ratio", s["restore_demand_ratio"], "-",
             "mean current in the first hour after power back / mean before the cut"),
            ("restart_rooms", s["n_rooms"], "rooms", "rooms on the same supply (ASSUMPTION)")):
        k.put(key, val, unit, desc, src("restart", how))
    k.put("restart_later_peak_reduction_pct",
          100.0 * (1.0 - s["peak_A_later_staggered_defrost"] / s["peak_A_later_staggered"]), "%",
          "reduction of the later peak when the defrosts are staggered too", src("restart", "from the two later peaks"))


def impact_numbers(k: KeyNumbers, imp: dict) -> None:
    """Energy, cost, CO2 and payback of both scenarios (with the tariff range) and the break-even stock value."""
    t = imp["table"].set_index(["scenario", "quantity"]).value
    sens = imp["sens"].set_index(["scenario", "quantity"])
    how = "impact.annual_impact / impact.sensitivity"
    for scen, tag in ((impact.POSTER, "poster_unit"), (impact.TWIN, "twin_room")):
        bound = " (upper bound: August penalty over the whole unnoticed period)" if scen == impact.TWIN else \
            " (Phase 1 poster ASSUMPTIONS)"
        energy = "energy saved" if scen == impact.POSTER else "energy saved (upper bound)"
        k.put(f"impact_{tag}_energy_saved_kWh_per_year", t[(scen, energy)], "kWh/year",
              f"{scen}: energy saved per year{bound}", src("impact", how))
        for q, unit, key in (("cost saved", "TND/year", "cost_saved_TND_per_year"),
                             ("CO2 avoided", "kg CO2/year", "co2_avoided_kg_per_year"),
                             ("payback", "months", "payback_months")):
            note = bound
            if scen == impact.TWIN and q == "payback":
                note = " (LOWER bound: the saving is an upper bound, so the payback is at least this long)"
            k.put(f"impact_{tag}_{key}", t[(scen, q)], unit, f"{scen}: {q}{note}", src("impact", how))
            k.put(f"impact_{tag}_{key}_low", sens.low[(scen, q)], unit,
                  f"{scen}: {q}, low end of the tariff / CO2-factor range", src("impact", how))
            k.put(f"impact_{tag}_{key}_high", sens.high[(scen, q)], unit,
                  f"{scen}: {q}, high end of the tariff / CO2-factor range", src("impact", how))
    k.put("impact_twin_room_kWh_per_day_normal", t[(impact.TWIN, "energy use, normal")], "kWh/day",
          "v2 twin room, normal operation, Tunis August ambient", src("impact", how))
    k.put("impact_twin_room_kWh_per_day_fouled", t[(impact.TWIN, "energy use, fouled condenser")], "kWh/day",
          "v2 twin room with a fouled condenser", src("impact", how))
    k.put("break_even_stock_value_TND", t[(impact.BOTH, "break-even stock value per cut")], "TND",
          "one avoided loss of stock worth at least this pays for the device (= device cost, ASSUMPTION); "
          "no published food-loss figure exists", src("impact", how))


def key_numbers(det: dict, st: dict, val: dict, rs: dict, imp: dict, abl: pd.DataFrame, cyc: Mapping,
                s: Settings) -> KeyNumbers:
    """Every number the report and the slides may quote."""
    k = KeyNumbers()
    k.put("run_mode", "quick (CI, small n)" if s.quick else "full", "text", "run size of this results set",
          "scripts/run_all.py")
    detection_numbers(k, det, s)
    safetime_numbers(k, st, s)
    validation_numbers(k, val)
    restart_numbers(k, rs)
    impact_numbers(k, imp)
    how = src("ablation", "evaluation.ablation_table, each variant calibrated on its own normal runs")
    for name in abl.index:
        tag, r = name.replace(" ", "_"), abl.loc[name]
        k.put(f"ablation_{tag}_rule_detection_rate", r.rule_detection_rate, "fraction",
              f"ablation row '{name}': rules detection rate over the 4 faults ({s.ablation_seeds} seed(s))", how)
        k.put(f"ablation_{tag}_rule_false_per_7d_ub95", r.rule_false_per_7d_test_ub95, "per 7 days",
              f"ablation row '{name}': 95 % upper bound of the rule false alarm rate (fresh block)", how)
        k.put(f"ablation_{tag}_kwh_per_day", r.kwh_per_day_normal, "kWh/day",
              f"ablation row '{name}': energy of the normal runs", how)
        k.put(f"ablation_{tag}_food_8C_min", r.product_safe_time_8C_min, "min",
              f"ablation row '{name}': true food time to 8 C in the campaign's 3 h cuts without ice", how)
    for name in ("t_on_min", "t_off_min", "duty", "theory_t_on_min", "theory_t_off_min", "theory_duty", "n_cycles"):
        k.put(f"v1_cycle_{name}", cyc[name], "min" if name.endswith("_min") else "-",
              f"team's v1 twin, normal cycle: {name.replace('_', ' ')} (median over 24 h, or analytic theory)",
              "scripts/run_all.py cycle_check (features.cycle_features, twin.theory_cycle); fig2")
    return k


#: (label, key, format) of the printed / CSV key-results table (all values from key_numbers.json).
#: ``LEAK_ROWS`` expands to one row per leak onset and window found in the key numbers.
LEAK_ROWS = "leak rows"
KEY_ROWS = (
    ("Fouled condenser detected (rules, 36 h, all onsets)", "detection_rules_fouled_condenser_label", "{}"),
    LEAK_ROWS,
    ("Door open detected (rules, all onsets)", "detection_rules_door_open_label", "{}"),
    ("Power cut detected (rules, all onsets)", "detection_rules_power_cut_label", "{}"),
    ("Median delay, fouled condenser", "detection_delay_median_h_rules_fouled_condenser", "{:.1f}"),
    ("Median delay, refrigerant leak (detected runs)", "detection_delay_median_h_rules_refrigerant_leak", "{:.1f}"),
    ("Capacity lost when the leak is flagged (median)", "leak_loss_at_detection_median_pct", "{:.0f}"),
    ("Median delay, door open", "detection_delay_median_h_rules_door_open", "{:.2f}"),
    ("Median delay, power cut", "detection_delay_median_h_rules_power_cut", "{:.2f}"),
    ("False alarms, rules, fresh normal block", "false_alarms_rules_test_label", "{}"),
    ("False alarms, Isolation Forest, fresh normal block", "false_alarms_iforest_test_label", "{}"),
    ("Length of the fresh normal block", "false_alarms_test_days", "{:.0f}"),
    ("Food safe time to 8 C, no ice", "food_safe_time_8C_no_pcm_min", "{:.0f}"),
    ("Food safe time to 8 C, 3 kg ice", "food_safe_time_8C_pcm_3kg_min", "{:.0f}"),
    ("Food safe time to 8 C, 6 kg ice", "food_safe_time_8C_pcm_6kg_min", "{:.0f}"),
    ("PCM gain to 8 C, 6 kg ice", "pcm_gain_8C_pcm_6kg_min", "{:.0f}"),
    ("Food forecast bias to 8 C, no ice", "forecast_bias_8C_no_pcm_min", "{:+.1f}"),
    ("Food forecast bias to 8 C, 6 kg ice", "forecast_bias_8C_pcm_6kg_min", "{:+.1f}"),
    ("Food forecast band to 8 C, no ice", "forecast_band_8C_no_pcm_summary", "{}"),
    ("Food forecast band to 8 C, 6 kg ice", "forecast_band_8C_pcm_6kg_summary", "{}"),
    ("Forecast bias without ambient probe, no ice", "fallback_ambient_bias_8C_no_pcm_min", "{:+.1f}"),
    ("Restart peak, simultaneous", "restart_peak_simultaneous_A", "{:.1f}"),
    ("Restart peak, staggered", "restart_peak_staggered_A", "{:.1f}"),
    ("Later peak, staggered restart + staggered defrost", "restart_peak_later_staggered_defrost_A", "{:.1f}"),
    ("Payback, Phase 1 poster unit (superseded ASSUMPTIONS)", "impact_poster_unit_payback_months", "{:.1f}"),
    ("Payback, twin room (saving is an upper bound)", "impact_twin_room_payback_months", ">= {:.1f}"),
    ("Break-even stock value per cut", "break_even_stock_value_TND", "{:.0f}"),
    ("First-order fit RMSE on literature curves (min)", "bench_fit_rmse_min_C", "{:.2f}"),
    ("First-order fit RMSE on literature curves (max, ice curves)", "bench_fit_rmse_max_C", "{:.2f}"),
)


def _leak_rows(k: KeyNumbers) -> list[tuple[str, str, str]]:
    """One key-table row per leak onset (headline 36 h window, then the sensitivity window)."""
    prefix = "detection_rules_refrigerant_leak_onset_"
    rows = []
    for key in k:
        if key.startswith(prefix) and key.endswith("_label"):
            parts = key.removeprefix(prefix).removesuffix("_label").split("_")
            window = (f"{parts[1][:-1]} h window, SENSITIVITY" if len(parts) > 2
                      else f"{FAULTS.duration_h - FAULTS.onset_h:g} h")
            rows.append((f"Refrigerant leak detected (rules, {window}, onset {onset_label(float(parts[0][:-1]))})",
                         key, "{}"))
    return rows


def key_results_table(k: KeyNumbers) -> pd.DataFrame:
    """Headline table: label, formatted value, unit, description and source (all from ``k``)."""
    rows = []
    for row in KEY_ROWS:
        for label, key, fmt in (_leak_rows(k) if row == LEAK_ROWS else [row]):
            e = k[key]
            value = "n/a" if e["value"] is None else fmt.format(e["value"])
            rows.append(dict(quantity=label, value=value, unit=e["unit"], key=key, description=e["description"],
                             source=e["source"]))
    return pd.DataFrame(rows)


# =============== figures ===============
def _fig(rows: int = 1, cols: int = 1, h: float | None = None, **kw) -> tuple[plt.Figure, np.ndarray]:
    """Figure of the project size (width ``REPORT.fig_w_in``), axes always as an array."""
    fig, ax = plt.subplots(rows, cols, figsize=(REPORT.fig_w_in, h or REPORT.fig_h_in * rows), squeeze=False, **kw)
    return fig, ax.ravel()


def _flow(ax: plt.Axes, y: float, h: float, boxes: Sequence[tuple[str, str]], arrow_color: str,
          gap: float = 0.3) -> list[tuple[float, float]]:
    """A row of equal rounded boxes ``(text, edge colour)`` joined by arrows; returns each box's (x, width)."""
    w = (10.0 - gap * (len(boxes) - 1)) / len(boxes)
    xs = []
    for i, (text, edge) in enumerate(boxes):
        x = i * (w + gap)
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12", fc="white",
                                    ec=edge, lw=1.6, clip_on=False))
        ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=REPORT.font_size - 2)
        if i:
            ax.add_patch(FancyArrowPatch((x - gap, y + h / 2), (x, y + h / 2), arrowstyle="-|>", mutation_scale=11,
                                         color=arrow_color, lw=1.4, clip_on=False, shrinkA=0, shrinkB=1))
        xs.append((x, w))
    return xs


def fig1_asis_tobe(out: Path) -> Path:
    """Process diagram: AS-IS (no monitoring) vs TO-BE (sensors -> MQTT -> analytics -> alert -> action)."""
    fig, (ax,) = _fig(h=4.4)
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6.0)
    ax.axis("off")
    grey, warn, blue, green = "#999999", plotstyle.color("power_cut"), OKABE_ITO[0], OKABE_ITO[2]
    ax.text(0, 5.95, "AS-IS: no monitoring, the owner finds out too late", fontweight="bold", color=warn, va="top")
    _flow(ax, 3.95, 1.2, (("Cold room\nnot monitored", grey), ("Paper log\nby hand", grey),
                          ("Fault or\npower cut", grey), ("Found hours\nlater:\nfood lost", warn)), grey)
    ax.text(0, 3.45, "TO-BE: alerts within minutes (door, cut) to hours (slow faults)", fontweight="bold",
            color=blue, va="top")
    xs = _flow(ax, 1.35, 1.55, (("ESP32 +\n4 DS18B20,\ndoor, current,\nmains", blue), ("MQTT", blue),
                                ("Analytics:\nfaults +\nfood safe\ntime", blue),
                                ("Dashboard\n+ Telegram\nalert", blue), ("Owner acts\nin minutes", green)), blue)
    (xa, wa), (xd, wd) = xs[2], xs[3]
    ax.add_patch(FancyBboxPatch((xa, 0.0), xd + wd - xa, 0.85, boxstyle="round,pad=0.02,rounding_size=0.12",
                                fc="white", ec=green, lw=1.6, clip_on=False))
    ax.text((xa + xd + wd) / 2, 0.425, "automatic HACCP daily log", ha="center", va="center",
            fontsize=REPORT.font_size - 2)
    ax.add_patch(FancyArrowPatch((xa + wa / 2, 1.35), (xa + wa / 2, 0.85), arrowstyle="-|>", mutation_scale=11,
                                 color=green, lw=1.4, clip_on=False, shrinkA=0, shrinkB=1))
    return plotstyle.save(fig, out / "fig1_asis_tobe.png")


def fig2_normal_vs_theory(out: Path, meas: Mapping, cfg: ReportConfig = REPORT) -> Path:
    """v1 thermostat cycle against its analytic ON/OFF times (``meas`` from :func:`cycle_check`);
    v2 normal day (air, food, ambient, defrost)."""
    v1 = meas["frame"]
    v2 = twin_v2.simulate("normal", hours=24.0, seed=cfg.scenario_seed)
    fig, (a, b) = _fig(2, 1, h=6.6)
    w = v1[v1.t_s <= cfg.trace_h * 3600]
    a.axhspan(ROOM.T_set - ROOM.band, ROOM.T_set + ROOM.band, color=OKABE_ITO[5], alpha=0.15, lw=0,
              label="thermostat band")
    a.plot(w.t_s / 3600, w.T_room, color=plotstyle.color("normal"), lw=1.0, label="air (measured)")
    a.set_xlabel("time (h)")
    a.set_ylabel("air temperature (°C)")
    a.set_title(f"v1 twin: ON/OFF {meas['t_on_min']:.1f}/{meas['t_off_min']:.1f} min, theory "
                f"{meas['theory_t_on_min']:.1f}/{meas['theory_t_off_min']:.1f} min "
                f"(duty {meas['duty']:.2f} vs {meas['theory_duty']:.2f})", loc="left")
    a.legend(loc="upper right", ncols=2)
    a.set_ylim(ROOM.T_set - 2 * ROOM.band, ROOM.T_set + 2.5 * ROOM.band)
    h = v2.t_s / 3600
    defrost = twin_v2.defrost_mask(v2.t_s.to_numpy(), np.zeros(len(v2), bool), TwinFeatures())
    b.fill_between(h, 0, 1, where=defrost, transform=b.get_xaxis_transform(), color="#999999", alpha=0.3, lw=0,
                   label="defrost")
    b.plot(h, v2.T_room, color=plotstyle.color("normal"), lw=0.7, label="air (measured)")
    b.plot(h, v2.T_prod_true, color=OKABE_ITO[6], lw=1.8, label="food (product node)")
    b.set_xlabel("time of day (h)")
    b.set_ylabel("temperature (°C)")
    b.set_xticks(range(0, 25, 4))
    t2 = b.twinx()
    t2.plot(h, v2.T_out, color=OKABE_ITO[1], lw=1.4, ls="--",
            label="ambient (right)")
    t2.set_ylabel("ambient (°C)")
    t2.grid(False)
    t2.spines["right"].set_visible(True)
    hs, ls = b.get_legend_handles_labels()
    hs2, ls2 = t2.get_legend_handles_labels()
    b.legend(hs + hs2, ls + ls2, loc="upper left", ncols=2, fontsize=REPORT.font_size - 2)
    b.set_ylim(None, b.get_ylim()[1] + 2.5)
    b.set_title(f"v2 twin: Tunis August day, {V2_PARAMS.defrost_per_day} defrosts; "
                f"food stays at {v2.T_prod_true.min():.1f}-{v2.T_prod_true.max():.1f} °C", loc="left")
    fig.tight_layout()
    return plotstyle.save(fig, out / "fig2_normal_vs_theory.png")


def fig3_fault_scenarios(out: Path, frames: Mapping[str, pd.DataFrame]) -> Path:
    """The signal each fault changes, fault run vs normal run of the same seed (v2 twin)."""
    normal = frames["normal"]
    dt = ROOM.dt
    fig, ax = _fig(2, 2, h=6.2)
    onset = FAULTS.onset_h

    def hours(f: pd.DataFrame) -> pd.Series:
        return f.t_s / 3600 - onset

    def roll(f: pd.DataFrame, col: str, h: float) -> pd.Series:
        return f[col].rolling(int(h * 3600 / dt), min_periods=1).mean()

    panels = (("fouled_condenser", "T_cond", 1.0, "condenser probe,\n1-h mean (°C)"),
              ("refrigerant_leak", "compressor_on", 6.0, "compressor duty,\n6-h mean (%)"),
              ("door_open", "T_room", None, "air temperature (°C)"),
              ("power_cut", "T_room", None, "temperature (°C)"))
    for a, (name, col, win, ylabel) in zip(ax, panels):
        f = frames[name]
        scale = 100.0 if col == "compressor_on" else 1.0
        if win:
            a.plot(hours(normal), scale * roll(normal, col, win), color=plotstyle.color("normal"), label="normal")
            a.plot(hours(f), scale * roll(f, col, win), color=plotstyle.color(name), label=LABEL[name])
            a.set_xlim(-6, FAULTS.duration_h - onset)
        else:
            lo, hi = -0.5, (FAULTS.cut_h + 2.5 if name == "power_cut" else 1.5)
            sel = (hours(f) >= lo) & (hours(f) <= hi)
            seln = (hours(normal) >= lo) & (hours(normal) <= hi)
            flag = f.door_open > 0 if name == "door_open" else f.mains_ok == 0
            a.fill_between(hours(f)[sel], 0, 1, where=flag[sel], transform=a.get_xaxis_transform(),
                           color=plotstyle.color(name), alpha=0.15, lw=0,
                           label="door open" if name == "door_open" else "no mains")
            a.plot(hours(normal)[seln], normal[col][seln], color=plotstyle.color("normal"), lw=0.8, label="normal")
            a.plot(hours(f)[sel], f[col][sel], color=plotstyle.color(name), lw=1.0, label=f"{LABEL[name]}, air")
            if name == "power_cut":
                a.plot(hours(f)[sel], f.T_prod_true[sel], color=OKABE_ITO[6], lw=1.8, label="food")
                a.axhline(T8, color="#999999", ls=":", lw=1.2)
                a.text(hi, T8, "8 °C ", ha="right", va="bottom", fontsize=REPORT.font_size - 2, color="#555555")
            a.set_xlim(lo, hi)
        a.axvline(0, color="#999999", ls="--", lw=1.0)
        a.set_title(LABEL[name], loc="left")
        a.set_ylabel(ylabel)
        a.set_xlabel("hours after onset")
        y0, y1 = a.get_ylim()
        a.set_ylim(y0, y1 + 0.55 * (y1 - y0))           # headroom so the legend never covers the data
        a.legend(loc="upper left", fontsize=REPORT.font_size - 2, ncols=2 if win else 1)
    fig.suptitle("Each fault changes a different logged signal (v2 twin, one run each)", x=0.01, ha="left",
                 fontsize=REPORT.font_size)
    fig.tight_layout()
    return plotstyle.save(fig, out / "fig3_fault_scenarios.png")


def fig4_detection_campaign(out: Path, det: dict, k: KeyNumbers) -> Path:
    """Detection rate (rules vs Isolation Forest) and rule delay per fault, false alarms in the title."""
    df, summ = det["v2"], det["summary"]["v2"]
    fig, (a, b) = _fig(1, 2, h=4.2)
    x = np.arange(len(FAULT_NAMES))
    for j, (m, pre, col) in enumerate((("rules", "rule", OKABE_ITO[0]), ("iforest", "iforest", OKABE_ITO[5]))):
        rate = [summ.loc[(f, m), "detection_rate"] for f in FAULT_NAMES]
        bars = a.bar(x + (j - 0.5) * 0.38, rate, 0.38, color=col, label=METHOD[m])
        for bar, f in zip(bars, FAULT_NAMES):
            g = df[df.fault == f]
            a.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.02,
                   count_label(int(g[f"{pre}_detected"].sum()), len(g)), ha="center", va="bottom",
                   fontsize=REPORT.font_size - 2, rotation=90)
    a.set_xticks(x, [SHORT[f] for f in FAULT_NAMES], fontsize=REPORT.font_size - 2)
    a.set_ylim(0, 1.6)
    a.set_yticks(np.linspace(0, 1, 6))
    a.set_ylabel("detection rate (fraction of runs)")
    a.legend(loc="upper center", ncols=2, fontsize=REPORT.font_size - 2)
    a.set_title("detection rate", loc="left")
    rng = np.random.default_rng(0)
    for i, f in enumerate(FAULT_NAMES):
        d = df[(df.fault == f) & df.rule_detected].rule_delay_h.to_numpy()
        b.scatter(i + rng.uniform(-0.15, 0.15, len(d)), d, s=14, color=plotstyle.color(f), alpha=0.7, lw=0)
        if len(d):
            b.hlines(np.median(d), i - 0.3, i + 0.3, color="black", lw=2)
    b.set_yscale("log")
    b.set_xticks(x, [SHORT[f] for f in FAULT_NAMES], fontsize=REPORT.font_size - 2)
    b.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    b.set_ylabel("delay after onset (h, log)")
    b.set_title("rule delay (bar = median)", loc="left")
    win = f"{FAULTS.duration_h - FAULTS.onset_h:g} h"
    others = ", ".join(f"{SHORT[f].replace(chr(10), ' ')} {k[f'detection_rules_{f}_label']['value']}"
                       for f in FAULT_NAMES if f != "refrigerant_leak")
    prefix = "detection_rules_refrigerant_leak_onset_"
    leak = [(key.removeprefix(prefix).removesuffix("_label"), v["value"]) for key, v in k.items()
            if key.startswith(prefix) and key.endswith("_label")]
    head = [f"{v} starting {onset_label(float(o[:-1]))}" for o, v in leak if "window" not in o]
    sens = [f"{v} ({onset_label(float(o.split('_')[0][:-1]))})" for o, v in leak if "window" in o]
    lines = [f"Rules within {win} of onset: {others}",
             f"leak {', '.join(head)} (it shows only in the hot afternoon)"]
    if sens:
        lines.append(f"leak within {REPORT.leak_window_h:g} h (sensitivity): {', '.join(sens)}")
    lines.append(f"False alarms in {k['false_alarms_test_days']['value']:.0f} new normal days: "
                 f"{k['false_alarms_rules_test_label']['value']}")
    fig.suptitle("\n".join(lines), x=0.01, ha="left", fontsize=REPORT.font_size)
    fig.tight_layout()
    return plotstyle.save(fig, out / "fig4_detection_campaign.png")


def fig5_pcm_power_cut(out: Path, frames: Mapping[str, pd.DataFrame], st: dict, k: KeyNumbers) -> Path:
    """Food (and air) temperature during a 4 h cut for each PCM case; title = headline gain."""
    fig, (a,) = _fig(h=4.2)
    t0 = PCM.onset_h * 3600
    one = st["pcm"].set_index("case")
    a.axvspan(0, PCM.cut_h * 60, color="#999999", alpha=0.12, lw=0, label="power cut")
    for c in CASES:
        f = frames[c]
        m = (f.t_s - t0) / 60
        sel = (m >= -30) & (m <= PCM.cut_h * 60 + 90)
        a.plot(m[sel], f.T_room_true[sel], color=plotstyle.color(c), lw=0.8, alpha=0.6)
        a.plot(m[sel], f.T_prod_true[sel], color=plotstyle.color(c), lw=2.0, label=f"{LABEL[c]}, food")
        x8 = one.loc[c, "product_safe_time_8C_min"]
        if np.isfinite(x8):
            a.plot([x8], [T8], "o", color=plotstyle.color(c), ms=6)
    a.axhline(T8, color="black", ls=":", lw=1.2)
    a.text(-25, T8 + 0.3, "8 °C food limit", fontsize=REPORT.font_size - 2)
    a.plot([], [], color="#999999", lw=0.8, label="thin line: air")
    a.set_xlabel("minutes after the power cut")
    a.set_ylabel("temperature (°C)")
    a.legend(loc="upper left", fontsize=REPORT.font_size - 2)
    g = k["pcm_gain_8C_pcm_6kg_min"]["value"]
    n = k["safetime_cuts_per_case"]["value"]
    a.set_title(f"6 kg of ice adds ~{g:.0f} min before the food reaches 8 °C\n"
                f"(mean over {n} cuts; one 4 h cut shown, dots = food at 8 °C)", loc="left")
    fig.tight_layout()
    return plotstyle.save(fig, out / "fig5_pcm_power_cut.png")


def fig6_safetime_vs_truth(out: Path, st: dict, k: KeyNumbers) -> Path:
    """Food forecast vs truth with the empirical band (probe and fallback ambient); legacy air Mc vs truth."""
    sw, fb = st["sw"], st["sw_fb"]
    fig, (a, b) = _fig(1, 2, h=4.0)
    for c in CASES:
        g, gf = sw[sw.case == c], fb[fb.case == c]
        yerr = np.vstack([g[f"{P8}_min"] - g[f"{P8}_lo_min"], g[f"{P8}_hi_min"] - g[f"{P8}_min"]])
        a.errorbar(g[f"{P8}_true_min"], g[f"{P8}_min"], yerr=yerr, fmt="o", ms=4, color=plotstyle.color(c),
                   elinewidth=0.8, capsize=2, label=LABEL[c])
        a.scatter(gf[f"{P8}_true_min"], gf[f"{P8}_min"], marker="x", s=22, color=plotstyle.color(c), lw=1.0)
        b.scatter(g["air_8C_true_min"], g["air_8C_Mc_min"], s=16, color=plotstyle.color(c), label=LABEL[c])
    a.scatter([], [], marker="x", color="#555555", label="no ambient\nprobe (25 °C)")
    food = [sw, fb]
    for ax_, pts, pad in ((a, [f[c] for f in food for c in (f"{P8}_true_min", f"{P8}_lo_min", f"{P8}_hi_min")], 15.0),
                          (b, [sw.air_8C_true_min, sw.air_8C_Mc_min], 10.0)):
        pts = np.concatenate([np.asarray(p, float) for p in pts])
        lim = [max(0.0, np.nanmin(pts) - pad), np.nanmax(pts) + pad]
        ax_.plot(lim, lim, color="#999999", lw=1.0, ls="--", zorder=0)
        ax_.set_xlim(lim)
        ax_.set_ylim(lim)
        ax_.set_xlabel("true time (min)")
    a.set_ylabel("forecast (min)")
    a.legend(loc="lower right", fontsize=REPORT.font_size - 2)
    a.set_title("food to 8 °C (bars = band)", loc="left", fontsize=REPORT.font_size - 1)
    b.set_title("air to 8 °C, legacy Mc", loc="left", fontsize=REPORT.font_size - 1)
    biases = [k[f"forecast_bias_8C_{c}_min"]["value"] for c in CASES]
    fbias = [k[f"fallback_ambient_bias_8C_{c}_min"]["value"] for c in CASES]
    fig.suptitle(f"Food forecast bias {min(biases):+.0f} to {max(biases):+.0f} min with the ambient probe,\n"
                 f"{min(fbias):+.0f} to {max(fbias):+.0f} min without it (+ = optimistic)\n"
                 f"{LABEL[CASES[-1]]}: {k[f'forecast_band_8C_{CASES[-1]}_summary']['value']}", x=0.01, ha="left",
                 fontsize=REPORT.font_size)
    fig.tight_layout()
    return plotstyle.save(fig, out / "fig6_safetime_vs_truth.png")


def fig7_literature_validation(out: Path, val: dict, k: KeyNumbers) -> Path:
    """Bench fits (data vs first-order and room + PCM model, RMSE in the legend) and the room checks."""
    ds, bench, rooms = val["ds"], val["bench"].set_index("curve_id"), val["rooms"]
    fig = plt.figure(figsize=(REPORT.fig_w_in, 8.4), layout="constrained")
    top, bottom = fig.subfigures(2, 1, height_ratios=(1.0, 1.15))
    a, b = top.subplots(), bottom.subplots()
    for i, cid in enumerate(REPORT.fig7_curves):
        row, first = bench.loc[cid], ds[ds.curve_id == cid].iloc[0]
        t, T, _ = validation.warming_segment(*validation.curve(ds, cid))
        col = OKABE_ITO[2 * i]
        name = "no PCM" if row.data_type == "B" else f"{first.pcm_amount} water"
        a.plot(t, T, "o", ms=2.5, color=col, alpha=0.5, label=f"{name}: data")
        tt = np.linspace(0, t.max(), 200)
        a.plot(tt, validation.first_order(tt, row.tau_h, row.T0_C, row.T_inf_C), color=col, ls="--", lw=1.4,
               label=f"{name}: first order, RMSE {row.rmse_C:.2f} °C")
        if row.pcm_fitted:
            m, t_melt, lf = validation.pcm_properties(first.pcm_type, first.pcm_amount)
            a.plot(tt, validation.pcm_curve(tt, row.pcm_T0_C, row.pcm_tau_h, row.pcm_C_J_per_K, row.pcm_hp_W_per_K,
                                            row.ambient_C, m, t_melt_C=t_melt, lf_J_per_kg=lf),
                   color=col, lw=1.8, label=f"{name}: room + PCM, RMSE {row.pcm_rmse_C:.2f} °C")
    a.set_xlabel("time after power-off (h)")
    a.set_ylabel("cabinet air (°C)")
    a.legend(loc="lower right", fontsize=REPORT.font_size - 2)
    cid0 = REPORT.fig7_curves[0]
    a.set_title(f"{ds[ds.curve_id == cid0].volume.iloc[0]} cabinet after power-off, {bench.loc[cid0, 'citation']}",
                loc="left", fontsize=REPORT.font_size - 1)
    r = rooms[rooms.kind == "range"].copy()
    r = r[np.isfinite(r.twin_value)]
    mid = np.sqrt(r.low * r.high)
    y = np.arange(len(r))[::-1]
    for yi, lo, hi, v, md, verdict in zip(y, r.low, r.high, r.twin_value, mid, r.verdict):
        ok = verdict in GOOD
        b.plot([lo / md, hi / md], [yi, yi], color="#999999", lw=5, solid_capstyle="butt", alpha=0.6)
        if lo == hi:
            b.plot([1, 1], [yi, yi], "|", color="#999999", ms=12, mew=2)
        b.plot([v / md], [yi], "o", color=OKABE_ITO[2] if ok else OKABE_ITO[3], ms=7)
    for yi, v2, md in zip(y, r.twin_v2_value, mid):
        if np.isfinite(v2):
            b.plot([v2 / md], [yi], "D", mfc="none", mec="black", ms=7, mew=1.4)
    b.set_xscale("log")
    ratios = np.concatenate([r.twin_value / mid, r.low / mid, r.high / mid])
    b.set_xlim(np.nanmin(ratios) / 10, np.nanmax(ratios) * 1.4)     # room on the left for the legend
    b.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    b.set_yticks(y, [f"{ROOM_CHECK_LABEL.get(c, c)} {ref}" for c, ref in zip(r.check_id, r.final_ref)],
                 fontsize=REPORT.font_size - 2)
    b.set_xlabel("twin value / geometric middle of the published range (log)")
    b.axvline(1, color="#999999", lw=0.8, ls=":")
    b.legend(handles=[plt.Line2D([], [], marker="o", ls="", color=OKABE_ITO[2], label="twin within / comparable"),
                      plt.Line2D([], [], marker="o", ls="", color=OKABE_ITO[3], label="twin outside"),
                      plt.Line2D([], [], marker="D", ls="", mfc="none", mec="black", label="v2 twin (headline)"),
                      Patch(color="#999999", alpha=0.6, label="published range")],
             loc="lower left", fontsize=REPORT.font_size - 2)
    n_ok = int(r.verdict.isin(GOOD).sum())
    b.set_title(f"room scale (team's v1 room parameters): {n_ok} of {len(r)} within or comparable",
                loc="left", fontsize=REPORT.font_size - 1)
    refs = ",".join(dict.fromkeys(ref for f in r.final_ref for ref in validation.split_refs(f)))
    bottom.supxlabel(textwrap.fill("Sources: " + cite_refs(refs, val["ref_map"]), 95), x=0.01, ha="left",
                     fontsize=REPORT.font_size - 2)
    fig.suptitle(f"First-order model fits {k['bench_curves_fitted']['value']} published warming curves:\n"
                 f"RMSE {k['bench_fit_rmse_nopcm_min_C']['value']:.2f}-{k['bench_fit_rmse_nopcm_max_C']['value']:.2f}"
                 f" °C without PCM, up to {k['bench_fit_rmse_max_C']['value']:.2f} °C with PCM",
                 x=0.01, ha="left", fontsize=REPORT.font_size)
    return plotstyle.save(fig, out / "fig7_literature_validation.png")


def fig8_staggered_restart(out: Path, rs: dict, k: KeyNumbers, cfg: ReportConfig = REPORT) -> Path:
    """Total compressor current after power back: zoom on the restart and the whole recovery window."""
    styles = {"simultaneous": ("simultaneous", plotstyle.color("power_cut"), 1.6),
              "staggered": ("staggered", OKABE_ITO[0], 1.4),
              "staggered_defrost": ("staggered + defrost offsets", OKABE_ITO[2], 1.0)}
    fig, (a, b) = _fig(2, 1, h=6.4)
    for name, tr in rs["traces"].items():
        label, colr, lw = styles[name]
        z = tr[tr.t_s <= cfg.restart_zoom_min * 60]
        if name != "staggered_defrost":     # same restart as "staggered"; differs only at the later defrosts
            a.step(z.t_s / 60, z.I_total_A, where="post", color=colr, lw=lw, label=label)
        b.step(tr.t_s / 3600, tr.I_total_A, where="post", color=colr, lw=lw, label=label)
    a.set_xlabel("minutes after power back")
    a.set_ylabel("total current (A)")
    a.legend(loc="upper right")
    a.set_title(f"restart: peak {k['restart_peak_simultaneous_A']['value']:.0f} A → "
                f"{k['restart_peak_staggered_A']['value']:.0f} A "
                f"({k['restart_peak_reduction_pct']['value']:.0f} % lower)", loc="left")
    b.set_xlabel("hours after power back")
    b.set_ylabel("total current (A)")
    b.legend(loc="upper right", fontsize=REPORT.font_size - 2)
    b.set_title(f"later peak at the end of synchronised defrosts: "
                f"{k['restart_peak_later_staggered_A']['value']:.0f} A; with defrost offsets "
                f"{k['restart_peak_later_staggered_defrost_A']['value']:.0f} A", loc="left",
                fontsize=REPORT.font_size - 1)
    worst = max(k["restart_peak_staggered_defrost_A"]["value"], k["restart_peak_later_staggered_defrost_A"]["value"])
    fig.suptitle(f"Staggered restart + staggered defrosts keep the peak ≤{worst:.1f} A\n"
                 f"(vs {k['restart_peak_simultaneous_A']['value']:.0f} A; {k['restart_rooms']['value']} rooms, "
                 f"starts {RESTART.delay_s:.0f} s apart)", x=0.01, ha="left", fontsize=REPORT.font_size)
    fig.tight_layout()
    return plotstyle.save(fig, out / "fig8_staggered_restart.png")


def fig9_impact(out: Path, imp: dict, k: KeyNumbers) -> Path:
    """Cost saved and payback for both scenarios, with the tariff range. The twin-room saving is an
    upper bound, so its payback is a lower bound (shown as >=)."""
    fig, (a, b) = _fig(1, 2, h=4.2)
    scen = (("poster_unit", OKABE_ITO[1], ""), ("twin_room", OKABE_ITO[0], "//"))
    for ax_, key, ylabel, ticks, prefix in (
            (a, "cost_saved_TND_per_year", "cost saved (TND / year)",
             ("poster unit\n(ASSUMPTIONS)", "twin room\n(upper bound)"), ("", "≤")),
            (b, "payback_months", "payback (months)",
             ("poster unit\n(ASSUMPTIONS)", "twin room\n(lower bound)"), ("", "≥"))):
        bars = []
        for i, (tag, col, hatch) in enumerate(scen):
            v = k[f"impact_{tag}_{key}"]["value"]
            lo, hi = k[f"impact_{tag}_{key}_low"]["value"], k[f"impact_{tag}_{key}_high"]["value"]
            ax_.bar(i, v, 0.6, color=col, hatch=hatch, ec="white")
            ax_.errorbar(i, v, yerr=[[v - min(lo, hi)], [max(lo, hi) - v]], color="black", capsize=4)
            bars.append((v, max(lo, hi)))
        top = max(hi for _, hi in bars) * 1.2
        for i, (v, hi) in enumerate(bars):
            ax_.text(i, hi + 0.03 * top, prefix[i] + (f"{v:.0f}" if v >= 10 else f"{v:.1f}"), ha="center",
                     va="bottom")
        ax_.set_xticks([0, 1], ticks, fontsize=REPORT.font_size - 2)
        ax_.set_ylabel(ylabel)
        ax_.set_ylim(0, top)
    sens = imp["sens"]
    days = sens[(sens.scenario == impact.TWIN) & sens.quantity.str.startswith("payback, fouling unnoticed")]
    a.set_title("whiskers: STEG tariff range", loc="left", fontsize=REPORT.font_size - 2)
    b.set_title(f"twin room, fouling unnoticed\n{' / '.join(q.split()[-2] for q in days.quantity)} days: "
                f"{' / '.join(f'≥{v:.0f}' for v in days.low)} months", loc="left", fontsize=REPORT.font_size - 2)
    be = k["break_even_stock_value_TND"]["value"]
    fig.suptitle(f"Payback {k['impact_poster_unit_payback_months']['value']:.1f} months (poster assumptions) vs "
                 f"≥{k['impact_twin_room_payback_months']['value']:.0f} months (twin room);\n"
                 f"one avoided loss of stock worth ≥{be:.0f} TND also pays for the device", x=0.01, ha="left",
                 fontsize=REPORT.font_size)
    fig.tight_layout()
    return plotstyle.save(fig, out / "fig9_impact.png")


# =============== main ===============
def print_table(t: pd.DataFrame) -> None:
    """Print the key-results table."""
    print("\nKey results (v2 twin; see results/key_numbers.json for sources)")
    w = max(len(q) for q in t.quantity)
    for q, v, u in zip(t.quantity, t.value, t.unit):
        print(f"  {q:<{w}}  {v:>16} {u}")


def run(results: Path, generated: Path, quick: bool) -> KeyNumbers:
    """Run every study and write every figure, table and the key numbers."""
    s = settings(quick)
    results.mkdir(parents=True, exist_ok=True)
    plotstyle.apply()
    steps: list[tuple[str, float]] = []
    t = time.perf_counter()

    def lap(name: str) -> None:
        nonlocal t
        steps.append((name, time.perf_counter() - t))
        print(f"[{name}] {steps[-1][1]:.1f} s", flush=True)
        t = time.perf_counter()

    frames = scenario_files(generated, s.ecfg)
    lap("scenario files")
    det = detection_study(s)
    lap("detection campaign")
    st = safetime_study(s)
    lap("safe-time sweeps and PCM")
    val = validation_study()
    add_v2_room_values(val, frames, st)
    lap("literature validation")
    rs = restart_study()
    lap("restart")
    imp = impact_study()
    lap("impact")
    abl = evaluation.ablation_table(s.ablation_seeds, list(s.ablation_variants), ecfg=s.ecfg)
    lap("ablation")

    cyc = cycle_check()
    k = key_numbers(det, st, val, rs, imp, abl, cyc, s)
    ref_map = val["ref_map"]
    key = key_results_table(k)
    write_table(key, results, "key_results")
    write_table(detection_table(det, s), results, "detection")
    write_table(safetime_table(st), results, "safetime")
    write_table(pcm_table(st), results, "pcm")
    write_table(validation_table(val), results, "validation")
    write_table(restart_table(rs, ref_map), results, "restart")
    write_table(impact_table(imp, ref_map), results, "impact")
    write_table(abl.reset_index().assign(
        note="each variant calibrated on its own normal runs; v1 = team's model (comparison)"), results, "ablation")
    write_json(k, results / "key_numbers.json")
    write_json(safetime_margins(st, s), results / "safetime_margins.json")
    lap("tables")

    fig1_asis_tobe(results)
    fig2_normal_vs_theory(results, cyc)
    fig3_fault_scenarios(results, frames)
    fig4_detection_campaign(results, det, k)
    fig5_pcm_power_cut(results, frames, st, k)
    fig6_safetime_vs_truth(results, st, k)
    fig7_literature_validation(results, val, k)
    fig8_staggered_restart(results, rs, k)
    fig9_impact(results, imp, k)
    lap("figures")
    print_table(key)
    print(f"\nTotal {sum(x for _, x in steps):.0f} s ({'quick' if quick else 'full'} run)")
    return k


def main(argv: Sequence[str] | None = None) -> None:
    """Command-line entry point."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--quick", action="store_true", help="CI run: 3 seeds, short blocks")
    p.add_argument("--results", type=Path, default=ROOT / "results", help="figures, tables, key_numbers.json")
    p.add_argument("--generated", type=Path, default=ROOT / "data" / "generated", help="scenario CSVs")
    args = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    run(args.results, args.generated, args.quick)


if __name__ == "__main__":
    main()
