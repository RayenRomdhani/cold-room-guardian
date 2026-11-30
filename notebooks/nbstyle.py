"""Display helpers for ``cold_room_guardian.ipynb``.

The notebook only reads what ``scripts/run_all.py`` wrote to ``results/``; this module turns those
numbers and tables into report-style output that survives GitHub's notebook renderer: plain HTML
tables with a few inline styles, numbered captions, figures at one width, and takeaway lines.
Every number shown comes from ``results/`` (or from ``coldroom.config`` for input parameters);
text templates refer to ``results/key_numbers.json`` entries by key, e.g. ``{tau_air_h:.2f}``.
"""
from __future__ import annotations

import html
import json
import math
import re
from pathlib import Path
from typing import Callable, Iterable, Sequence

import pandas as pd
from IPython.display import Image, display

ROOT = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
RES = ROOT / "results"
KN: dict = json.loads((RES / "key_numbers.json").read_text(encoding="utf-8"))
MARGINS: dict = json.loads((RES / "safetime_margins.json").read_text(encoding="utf-8"))

# Live-view palette: ink, steel (muted), ice, cold; signal only for alarms and missed limits.
INK, STEEL, ICE, COLD, SIGNAL = "#13212E", "#5B6B78", "#D6E6EE", "#1F6F8B", "#B42318"
SIGNAL_BG = "#FDECEA"
FIG_WIDTH = 720

#: Human-readable names for the identifiers used in the results tables.
LABELS = {
    "normal": "Normal",
    "fouled_condenser": "Fouled condenser",
    "refrigerant_leak": "Refrigerant leak",
    "door_open": "Door left open",
    "power_cut": "Power cut",
    "no_pcm": "No ice",
    "pcm_3kg": "3 kg ice",
    "pcm_6kg": "6 kg ice",
    "rules": "Rules",
    "iforest": "Isolation Forest",
    "v2": "v2, all additions",
    "v1": "v1, team model",
    "two_node": "air/product split",
    "cop_power": "COP power model",
    "summer_ambient": "summer ambient",
    "defrost": "timer defrost",
    "quantise": "DS18B20 quantisation",
    "anti_short_cycle": "anti-short-cycle delay",
    "run_variability": "run-to-run variability",
    "C": "°C",
    "-": "–",
}


def label(value: object) -> str:
    """Readable name of an internal identifier (``'v2 without cop_power'`` -> ``'v2 without COP power model'``)."""
    text = str(value)
    if text in LABELS:
        return LABELS[text]
    if text.startswith("v2 without "):
        return "v2 without " + LABELS.get(text[len("v2 without "):], text[len("v2 without "):])
    return text


def k(key: str):
    """Value of one entry of ``results/key_numbers.json``."""
    return KN[key]["value"]


def read(name: str) -> pd.DataFrame:
    """One results table (``results/<name>``)."""
    return pd.read_csv(RES / name, encoding="utf-8")


def covered(case: str, limit: int = 8) -> str:
    """Band coverage of the food safe-time forecast as ``'covered/n'`` (``results/safetime_margins.json``)."""
    return MARGINS[case][str(limit)]["covered"]


# ------------------------------------------------------------------ text

class _Context(dict):
    """Template lookup: extra keyword values first, then ``key_numbers.json``, HTML-escaped."""

    def __missing__(self, key: str):
        value = k(key)
        return html.escape(value) if isinstance(value, str) else value


def _inline(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", text)


def fmt(template: str, **extra) -> str:
    """Fill ``{key}`` / ``{key:.1f}`` from ``key_numbers.json`` (or ``extra``); ``**bold**`` and ``code``."""
    return _inline(template.format_map(_Context(extra)))


class _Block:
    """Display object with an HTML body and a plain-text fallback."""

    def __init__(self, body: str, text: str):
        self.body, self.text = body, text

    def _repr_html_(self) -> str:
        return self.body

    def __repr__(self) -> str:
        return self.text


def _plain(markup: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


def _caption(kind: str, n: int | None, text: str, top: str) -> str:
    lead = f"<strong>{kind} {n}.</strong> " if n is not None else ""
    return (f'<p style="max-width:{FIG_WIDTH}px;margin:{top} 0 6px 0;font-size:13px;'
            f'line-height:1.45;color:{STEEL}">{lead}{text}</p>')


def takeaway(template: str, **extra) -> None:
    """The finding of a section, as one blockquote line."""
    body = fmt(template, **extra)
    display(_Block(f'<blockquote style="margin:10px 0 4px 0;padding:6px 0 6px 14px;'
                   f'border-left:3px solid {COLD};max-width:{FIG_WIDTH}px;font-size:14px;'
                   f'line-height:1.5"><strong>Takeaway.</strong> {body}</blockquote>',
                   "Takeaway. " + _plain(body)))


def note(template: str, **extra) -> None:
    """A short generated paragraph (reading notes that need numbers)."""
    body = fmt(template, **extra)
    display(_Block(f'<p style="max-width:{FIG_WIDTH}px;margin:6px 0;font-size:14px;'
                   f'line-height:1.5">{body}</p>', _plain(body)))


def bullets(items: Iterable[str], **extra) -> None:
    """A generated bullet list (each item a template)."""
    lis = "".join(f'<li style="margin:3px 0">{fmt(t, **extra)}</li>' for t in items)
    display(_Block(f'<ul style="max-width:{FIG_WIDTH}px;font-size:14px;line-height:1.5;'
                   f'padding-left:20px">{lis}</ul>', _plain(lis.replace("</li>", "\n"))))


# ------------------------------------------------------------------ numbers and tables

def refs(citation) -> str:
    """Reference numbers of a citation string (``'Kim et al. 2006 [18]'`` -> ``'[18]'``)."""
    found = re.findall(r"\[\d+\]", str(citation))
    return ", ".join(found) if found else "–"


def _missing(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def num(v, spec: str | Callable | None = None) -> str:
    """Format one cell: ``spec`` is a format spec (``'.1f'``, ``'+.1f'``, ``'.0%'``), a callable,
    ``'text'`` or ``None`` (automatic rounding by magnitude)."""
    if _missing(v):
        return "–"
    if callable(spec):
        return str(spec(v))
    if spec == "text" or isinstance(v, str):
        return label(v)
    if isinstance(v, bool):
        return "yes" if v else "no"
    if spec:
        out = format(v, spec)
    elif float(v).is_integer() and abs(v) < 1e6:
        out = f"{int(v):,}"
    else:
        a = abs(float(v))
        out = format(v, ",.0f" if a >= 100 else ".1f" if a >= 10 else ".2f" if a >= 0.1 else ".3g")
    return out.replace(",", " ").replace("-", "−")


Col = tuple  # (source column, header, spec)


def _align(i: int, spec) -> str:
    return "left" if (i == 0 or spec in ("text", "html") or spec is refs) else "right"


def table(df: pd.DataFrame, cols: Sequence[Col], caption: str, n: int | None = None,
          flag: Callable[[pd.Series], Iterable[str]] | None = None, **extra) -> None:
    """Report table: chosen columns, readable headers with units, rounding, no index.

    ``cols`` lists ``(column, header, spec)``; ``spec`` as in :func:`num`, or ``'html'`` for cells
    that hold markup (symbols with subscripts). ``flag(row)`` returns the source columns of that
    row to mark in the signal colour (a missed target or a limit).
    """
    head = "".join(
        f'<th align="{_align(i, spec)}" style="background:{ICE};color:{INK};border-bottom:2px solid '
        f'{COLD};padding:6px 10px;text-align:{_align(i, spec)};font-weight:600;vertical-align:bottom">'
        f'{h}</th>' for i, (_, h, spec) in enumerate(cols))
    rows, text_rows = [], []
    for _, row in df.iterrows():
        marked = set(flag(row)) if flag else set()
        cells, text_cells = [], []
        for i, (c, _h, spec) in enumerate(cols):
            v = row[c]
            s = str(v) if spec == "html" else html.escape(num(v, spec))
            align = _align(i, spec)
            style = (f"border-bottom:1px solid {ICE};padding:5px 10px;text-align:{align};"
                     "font-variant-numeric:tabular-nums;vertical-align:top")
            if c in marked:
                style += f";background:{SIGNAL_BG};color:{SIGNAL};font-weight:600"
            cells.append(f'<td align="{align}" style="{style}">{s}</td>')
            text_cells.append(_plain(s))
        rows.append("<tr>" + "".join(cells) + "</tr>")
        text_rows.append(" | ".join(text_cells))
    cap = fmt(caption, **extra)
    body = (_caption("Table", n, cap, "14px")
            + f'<table style="width:auto;border-collapse:collapse;margin:0 0 10px 0;font-size:13px;'
              f'line-height:1.35"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>')
    text = ((f"Table {n}. " if n else "") + _plain(cap) + "\n" + " | ".join(_plain(h) for _, h, _ in cols)
            + "\n" + "\n".join(text_rows))
    display(_Block(body, text))


def params(rows: Sequence[tuple], caption: str, n: int | None = None) -> None:
    """Key parameters: ``(parameter, symbol, value, unit, source)`` rows."""
    df = pd.DataFrame(rows, columns=["parameter", "symbol", "value", "unit", "source"])
    table(df, [("parameter", "Parameter", "text"), ("symbol", "Symbol", "html"),
               ("value", "Value", None), ("unit", "Unit", "text"), ("source", "Source", "text")],
          caption, n)


def figure(path: str | Path, caption: str, n: int, **extra) -> None:
    """An existing results figure at the report width, with its numbered caption below."""
    p = Path(path)
    p = p if p.is_absolute() else RES / p
    cap = fmt(caption, **extra)
    display(Image(filename=str(p), width=FIG_WIDTH, alt=f"Figure {n}. " + _plain(cap)))
    display(_Block(_caption("Figure", n, cap, "2px"), f"Figure {n}. " + _plain(cap)))


# ================================================================== report tables
# Each function selects and labels the rows and columns of one results table (or of the
# configuration) for the notebook; the caption and the table number come from the notebook.

_FAULT_ORDER = ["fouled_condenser", "refrigerant_leak", "door_open", "power_cut"]

#: Cover rows: (key in table_key_results.csv, label, unit shown).
KEY_RESULTS = [
    ("detection_rules_fouled_condenser_label", "Fouled condenser detected within 36 h", "runs"),
    ("detection_rules_refrigerant_leak_onset_12h_label", "Refrigerant leak detected within 36 h, leak starts at 12:00", "runs"),
    ("detection_rules_refrigerant_leak_onset_24h_label", "Refrigerant leak detected within 36 h, leak starts at 00:00", "runs"),
    ("detection_rules_refrigerant_leak_onset_24h_48h_window_label", "Refrigerant leak, 00:00 start, 48 h window (sensitivity)", "runs"),
    ("detection_rules_door_open_label", "Door left open detected", "runs"),
    ("detection_rules_power_cut_label", "Power cut detected", "runs"),
    ("false_alarms_rules_test_label", "False alarms on fresh normal weeks, with 95 % upper bound", "episodes"),
    ("food_safe_time_8C_no_pcm_min", "Food time to 8 °C in a cut, no ice", "min"),
    ("food_safe_time_8C_pcm_6kg_min", "Food time to 8 °C in a cut, 6 kg of ice", "min"),
    ("forecast_band_8C_pcm_6kg_summary", "Safe-time forecast band, 6 kg of ice", ""),
    ("restart_peak_simultaneous_A", "Restart current peak, all rooms at once", "A"),
    ("restart_peak_staggered_A", "Restart current peak, staggered", "A"),
    ("impact_twin_room_payback_months", "Payback, twin room (lower bound)", "months"),
]
#: Cover rows that miss their target (shown in the signal colour).
KEY_RESULTS_MISSED = {"detection_rules_refrigerant_leak_onset_24h_label", "forecast_band_8C_pcm_6kg_summary"}


def key_results(caption: str, n: int) -> None:
    """Cover table; values copied verbatim from ``results/table_key_results.csv``."""
    src = pd.read_csv(RES / "table_key_results.csv", dtype=str, keep_default_na=False,
                      encoding="utf-8").set_index("key")
    df = pd.DataFrame([{"key": key, "result": name, "unit": unit,
                        "value": src.loc[key, "value"].replace(">=", "≥")}
                       for key, name, unit in KEY_RESULTS])
    table(df, [("result", "Result", "text"), ("value", "Value", None), ("unit", "Unit", "text")],
          caption, n, flag=lambda r: {"value"} if r["key"] in KEY_RESULTS_MISSED else set())


def twin_parameters(caption: str, n: int) -> None:
    """Curated parameters of the twin, values from ``coldroom.config``."""
    from coldroom.config import PCM, PRODUCT_PROBE, ROOM, V2_PARAMS as V2
    params([
        ("Room heat capacity (v1, lumped)", "C", ROOM.C / 1e3, "kJ/K", "team scripts, calibrated"),
        ("Wall conductance", "UA", ROOM.UA, "W/K", "team scripts; compared with [1] in §8"),
        ("Cooling capacity", "Q<sub>c</sub>", ROOM.Qc, "W", "team scripts; below published rooms, §8"),
        ("Thermostat set point", "T<sub>set</sub>", ROOM.T_set, "°C", "team scripts"),
        ("Thermostat half-band", "b", ROOM.band, "K", "team scripts"),
        ("Air-node heat capacity", "C<sub>air</sub>", V2.C_air / 1e3, "kJ/K", "ASSUMPTION: envelope from UA [1], steel skin"),
        ("Product-node heat capacity", "C<sub>prod</sub>", V2.C_prod / 1e3, "kJ/K", "ASSUMPTION: rest of C, light load"),
        ("Air–product conductance", "h<sub>ap</sub>", V2.h_ap, "W/K", "ASSUMPTION: surface coefficient [1] × crate area"),
        ("Food probe time constant", "τ<sub>p</sub>", PRODUCT_PROBE.tau_p_s / 3600, "h", "ASSUMPTION: C_prod / h_ap"),
        ("Fraction of the Carnot COP", "η<sub>C</sub>", V2.eta_carnot, "–", "Danfoss datasheets [23], [24]"),
        ("Power factor", "PF", V2.PF, "–", "[23], [24]"),
        ("Supply voltage", "V", V2.V_supply, "V", "IEC 60038 [42]"),
        ("August mean ambient", "T̄", V2.T_out_mean, "°C", "WMO normals, Tunis-Carthage [40]"),
        ("Daily ambient amplitude", "A", V2.T_out_amp, "K", "[40]"),
        ("Hour of the daily maximum", "h<sub>pk</sub>", V2.T_out_peak_h, "h", "ASSUMPTION"),
        ("Defrosts per day", "", V2.defrost_per_day, "–", "ASSUMPTION"),
        ("Defrost duration", "", V2.defrost_min, "min", "ASSUMPTION"),
        ("Defrost heater power", "P<sub>def</sub>", V2.defrost_W, "W", "ASSUMPTION"),
        ("Minimum compressor off time", "", V2.min_off_s, "s", "ASSUMPTION"),
        ("DS18B20 step at 12 bits", "Δ<sub>q</sub>", V2.ds18b20_step, "°C", "datasheet [41]"),
        ("Air–ice conductance per kg of ice", "h<sub>kg</sub>", PCM.h_per_kg, "W/K/kg", "ASSUMPTION"),
    ], caption, n)


def ablation(caption: str, n: int) -> None:
    """``results/table_ablation.csv``."""
    table(read("table_ablation.csv"), [
        ("variant", "Variant", "text"),
        ("rule_detection_rate", "Faults detected, rules", ".0%"),
        ("iforest_detection_rate", "Faults detected, Isolation Forest", ".0%"),
        ("rule_false_per_7d_test_ub95", "False alarms, 95 % bound (per 7 d)", ".2f"),
        ("kwh_per_day_normal", "Energy, normal (kWh/day)", ".2f"),
        ("product_safe_time_8C_min", "Food time to 8 °C (min)", ".0f"),
    ], caption, n)


def cycle_vs_theory(caption: str, n: int) -> None:
    """v1 thermostat cycle against the closed form (``key_numbers.json``)."""
    df = pd.DataFrame({
        "quantity": ["ON time (min)", "OFF time (min)", "Duty"],
        "twin": [k("v1_cycle_t_on_min"), k("v1_cycle_t_off_min"), k("v1_cycle_duty")],
        "theory": [k("v1_cycle_theory_t_on_min"), k("v1_cycle_theory_t_off_min"), k("v1_cycle_theory_duty")],
    })
    table(df.assign(diff=df.twin - df.theory),
          [("quantity", "Quantity", "text"), ("twin", "v1 twin, median over 24 h", ".2f"),
           ("theory", "Closed form", ".2f"), ("diff", "Difference", "+.3f")], caption, n)


def fault_parameters(caption: str, n: int) -> None:
    """Fault magnitudes, values from ``coldroom.config.FAULTS``."""
    from coldroom.config import FAULTS as F
    params([
        ("Fouled condenser: capacity lost", "φ", round(F.foul_loss * 100, 6), "%", "team scripts; inside NIST range [18]"),
        ("Fouled condenser: condensing temperature rise", "ΔT<sub>cond</sub>", F.foul_dtcond, "K", "team scripts; inside [18]"),
        ("Leak: capacity lost per hour of compressor run", "λ", round(F.leak_per_h * 100, 6), "%/h", "team scripts"),
        ("Leak: cap on the capacity lost", "L<sub>max</sub>", round(F.leak_max * 100, 6), "%", "team scripts; far above [18], §8"),
        ("Leak: evaporator probe rise per unit loss", "k<sub>e</sub>", F.leak_evap_rise, "K", "team scripts"),
        ("Door left open: heat load", "q<sub>door</sub>", F.door_q, "W", "team scripts"),
        ("Door left open: duration", "", F.door_min, "min", "team scripts"),
        ("Power cut: duration", "", F.cut_h, "h", "team scripts"),
    ], caption, n)


def detection_thresholds(caption: str, n: int) -> None:
    """Twin detection thresholds, values from ``coldroom.config.DETECTION_TWIN``."""
    from coldroom.config import DETECTION_TWIN as D
    params([
        ("Rule window", "", D.window_h, "h", "team rules"),
        ("Fouled condenser: duty above normal by", "", round(D.duty_rel * 100, 6), "%", "calibrated on normal runs"),
        ("Fouled condenser: condenser above normal by", "", D.tcond_fault_C, "K", "team rules"),
        ("Leak: condenser within normal by", "", D.tcond_ok_C, "K", "calibrated on normal runs"),
        ("Leak: robust score on duty and pull-down", "k<sub>leak</sub>", D.k_leak, "σ", "calibrated on normal runs"),
        ("Door and cut: robust score on ON/OFF time", "k<sub>event</sub>", D.k_event, "σ", "calibrated on normal runs"),
        ("Door contact open longer than", "", D.door_min_s / 60, "min", "team rules"),
        ("Alarm episode cool-down", "", D.cooldown_h, "h", "team rules"),
    ], caption, n)


def detection_per_onset(caption: str, n: int) -> None:
    """``results/table_detection.csv``: per-onset rows, rules and Isolation Forest side by side."""
    det = read("table_detection.csv")
    det = det[det.role.str.contains("per onset")]
    rows = det[det.method == "rules"].merge(
        det[det.method == "iforest"][["role", "fault", "onset", "detected"]],
        on=["role", "fault", "onset"], suffixes=("", "_if"))
    rows = rows.assign(rank=rows.fault.map(_FAULT_ORDER.index)).sort_values(
        ["rank", "detection_window", "onset"], ascending=[True, True, False])
    table(rows, [
        ("fault", "Fault", "text"), ("onset", "Onset", None),
        ("detection_window", "Window", lambda w: w.replace(" after onset", "")),
        ("detected", "Rules: detected / runs", None),
        ("median_delay_h", "Median delay (h)", ".2f"), ("p90_delay_h", "90th pct delay (h)", ".2f"),
        ("detected_if", "Isolation Forest: detected / runs", None),
    ], caption, n, flag=lambda r: {"detected"} if r.detected.startswith("0/") else set())


def false_alarms(caption: str, n: int) -> None:
    """False alarms with their one-sided 95 % upper bound (``key_numbers.json``)."""
    df = pd.DataFrame([
        ("Rules", "fresh normal weeks", k("false_alarms_rules_test"), k("false_alarms_test_days"),
         k("false_alarms_rules_test_ub95_per_7d")),
        ("Isolation Forest", "fresh normal weeks", k("false_alarms_iforest_test"), k("false_alarms_test_days"),
         k("false_alarms_iforest_test_ub95_per_7d")),
        ("Rules", "fault runs, before the onset", k("false_alarms_rules_pre_onset"), None,
         k("false_alarms_rules_pre_onset_ub95_per_7d")),
    ], columns=["detector", "block", "episodes", "days", "ub95"])
    table(df, [("detector", "Detector", "text"), ("block", "Normal data", "text"),
               ("episodes", "Alarm episodes", None), ("days", "Days", ".0f"),
               ("ub95", "95 % upper bound (per 7 days)", ".2f")], caption, n)


def pcm_cases(caption: str, n: int) -> None:
    """``results/table_pcm.csv``."""
    table(read("table_pcm.csv"), [
        ("case", "Case", "text"), ("pcm_kg", "Ice (kg)", ".0f"),
        ("food_8C_mean_min", "Food to 8 °C, mean (min)", ".0f"), ("food_8C_std_min", "SD (min)", ".1f"),
        ("food_8C_gain_mean_min", "Gain to 8 °C (min)", "+.0f"),
        ("food_4C_mean_min", "Food to 4 °C, mean (min)", ".0f"),
        ("food_4C_gain_mean_min", "Gain to 4 °C (min)", "+.0f"),
    ], caption, n)


_SAFETIME_VARIANTS = {
    "headline": "Ambient probe, 8 °C (headline)",
    "sensitivity: 4 C limit": "Ambient probe, 4 °C",
    "sensitivity: no ambient probe, T_out = 25 C assumed": "No ambient probe (25 °C assumed), 8 °C",
}


def safetime(caption: str, n: int) -> None:
    """``results/table_safetime.csv``: food forecast on the v2 test cuts; coverage below target flagged."""
    from coldroom.config import EVALUATION
    st = read("table_safetime.csv")
    st = st[st.role.isin(list(_SAFETIME_VARIANTS)) & (st.twin == "v2")
            & ((st.limit_C == 8) | (st.role == "sensitivity: 4 C limit"))]
    st = st.assign(variant=st.role.map(_SAFETIME_VARIANTS),
                   cover=[f"{round(c * m)}/{m}" for c, m in zip(st.emp_band_coverage, st.n_valid)])
    table(st, [
        ("variant", "Variant", "text"), ("case", "Ice", "text"),
        ("bias_min", "Mean error (min)", "+.1f"), ("worst_optimistic_min", "Worst optimistic (min)", ".1f"),
        ("margin_lo_min", "Lower margin (min)", ".1f"), ("cover", "Band covers", None),
    ], caption, n, target=EVALUATION.margin_coverage,
        flag=lambda r: {"cover"} if r.emp_band_coverage < EVALUATION.margin_coverage else set())


def bench_fits(caption: str, n: int) -> None:
    """``results/table_validation.csv``, bench scale."""
    val = read("table_validation.csv")
    table(val[val.scale == "bench"], [
        ("item", "Curve", "text"), ("verdict", "Fit", "text"), ("value", "τ (h)", ".2f"),
        ("rmse_C", "First-order RMSE (°C)", ".2f"), ("r2", "R²", ".3f"),
        ("pcm_model_rmse_C", "Room + ice RMSE (°C)", ".2f"), ("citation", "Source", refs),
    ], caption, n)


def room_checks(caption: str, n: int) -> None:
    """``results/table_validation.csv``, room scale; v2 values below their published range flagged."""
    val = read("table_validation.csv")
    table(val[val.scale == "room"], [
        ("quantity", "Quantity", "text"), ("value", "Twin v1", None), ("twin_v2_value", "Twin v2", ".2f"),
        ("low", "Published low", None), ("high", "Published high", None), ("unit", "Unit", "text"),
        ("verdict", "Verdict (v1)", "text"), ("citation", "Source", refs),
    ], caption, n, flag=lambda r: {"twin_v2_value"} if r.twin_v2_value < r.low else set())


def impact_inputs(caption: str, n: int) -> None:
    """Impact inputs, values from ``coldroom.config``."""
    from coldroom.config import IMPACT as I, IMPACT_SCENARIOS as S
    params([
        ("Electricity tariff, STEG BT non-residential", "", I.tariff_TND_per_kWh, "TND/kWh", "[26], [27]"),
        ("Tariff, lower bound (sensitivity)", "", I.tariff_low_TND_per_kWh, "TND/kWh", "[26], [27]"),
        ("Grid emission factor", "", I.co2_kg_per_kWh, "kg CO₂/kWh", "IEA 2023 via [30]"),
        ("Alternative emission factor", "", S.co2_alt_kg_per_kWh, "kg CO₂/kWh", "IFI 2019 [29]"),
        ("Device cost", "", I.device_cost_TND, "TND", "ASSUMPTION: top of the brief's range"),
        ("Fouling unnoticed without the monitor", "d<sub>unnoticed</sub>", S.fouled_unnoticed_days, "days/year", "ASSUMPTION"),
        ("Cleaning delay with the monitor", "d<sub>monitor</sub>", S.detect_delay_days, "days", "ASSUMPTION"),
        ("Poster unit power (superseded)", "", I.unit_power_kW, "kW", "ASSUMPTION, poster"),
        ("Poster duty (superseded)", "", I.duty, "–", "ASSUMPTION, poster"),
        ("Poster saving fraction (superseded)", "", I.saving_fraction, "–", "ASSUMPTION, poster"),
    ], caption, n)


def impact(caption: str, n: int) -> None:
    """``results/table_impact.csv``: twin room first, the poster scenario labelled superseded."""
    imp = read("table_impact.csv")
    names = {"twin room": "Twin room", "both": "Both", "poster unit": "Poster unit (superseded)"}
    imp = imp.assign(
        scenario_label=imp.scenario.map(names),
        rank=imp.scenario.map({"twin room": 0, "both": 1, "poster unit": 2}),
        range=[f"{num(lo)}–{num(hi)}" if not (_missing(lo) or _missing(hi)) else "–"
               for lo, hi in zip(imp.low, imp.high)],
    ).sort_values("rank", kind="stable")
    table(imp, [("scenario_label", "Scenario", "text"), ("quantity", "Quantity", "text"),
                ("value", "Value", None), ("range", "Range over tariff and factor", None),
                ("unit", "Unit", "text")], caption, n)


def restart_inputs(caption: str, n: int) -> None:
    """``results/table_restart.csv``, input rows."""
    rst = read("table_restart.csv")
    table(rst[rst.strategy == "input"], [("quantity", "Parameter", "text"), ("value", "Value", None),
                                         ("unit", "Unit", "text"), ("source", "Source", "text")], caption, n)


def restart(caption: str, n: int) -> None:
    """``results/table_restart.csv``, result rows."""
    rst = read("table_restart.csv")
    rst = rst[rst.strategy != "input"].assign(strategy=lambda d: d.strategy.str.capitalize())
    table(rst, [("strategy", "Strategy", "text"), ("quantity", "Quantity", "text"),
                ("value", "Value", None), ("unit", "Unit", "text")], caption, n)


__all__ = ["k", "read", "covered", "fmt", "takeaway", "note", "bullets", "num", "refs", "table",
           "params", "figure", "key_results", "twin_parameters", "ablation", "cycle_vs_theory",
           "fault_parameters", "detection_thresholds", "detection_per_onset", "false_alarms",
           "pcm_cases", "safetime", "bench_fits", "room_checks", "impact_inputs", "impact",
           "restart_inputs", "restart"]
