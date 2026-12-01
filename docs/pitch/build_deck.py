"""Build the pitch deck docs/pitch/deck.pptx (Cold-Room Guardian, TSYP14 IEEE IAS challenge).

Run from the project root:
    python docs/pitch/build_deck.py

Every figure on the slides is read from results/key_numbers.json or the results tables, so
a new results run gives a new deck. Colours match the live web view (dashboard/web/app.css).
Font: Segoe UI (Semibold for emphasis). IBM Plex Sans, used by the web view, ships only as
.woff2 in dashboard/web/fonts, which PowerPoint cannot embed; Segoe UI is the web view's own
fallback (app.css --font) and is present on every Windows laptop. Arial was tried first, but on
the team laptop the Arial Regular face is not registered and PowerPoint drew it as italic.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "deck.pptx"

# ---------------------------------------------------------------- tokens (dashboard/web/app.css)
FROST = RGBColor(0xF5, 0xF8, 0xFA)
INK = RGBColor(0x13, 0x21, 0x2E)
STEEL = RGBColor(0x61, 0x71, 0x81)
ICE = RGBColor(0xD6, 0xE6, 0xEE)
COLD = RGBColor(0x1F, 0x6F, 0x8B)
FOOD = RGBColor(0x2E, 0x4A, 0x62)
AMBER = RGBColor(0x9A, 0x60, 0x10)
SIGNAL = RGBColor(0xB4, 0x23, 0x18)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
MIST = RGBColor(0x9F, 0xB4, 0xC4)  # secondary text on ink (contrast 7:1)
FONT = "Segoe UI"  # the web view's own fallback after IBM Plex Sans (app.css --font)
FONT_BOLD = "Segoe UI Semibold"

W, H = Inches(13.333), Inches(7.5)
MX = Inches(0.75)  # side margin
CW = W - 2 * MX  # content width

# ---------------------------------------------------------------- numbers
KN = json.loads((ROOT / "results" / "key_numbers.json").read_text(encoding="utf-8"))


def kn(key: str) -> float | str:
    return KN[key]["value"]


def f1(x: float) -> str:
    return f"{x:.1f}"


def f0(x: float) -> str:
    return f"{x:.0f}"


def table(name: str) -> list[dict]:
    with open(ROOT / "results" / name, encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


SAFE = {k: kn(f"food_safe_time_8C_{k}_min") for k in ("no_pcm", "pcm_3kg", "pcm_6kg")}
GAIN = {k: kn(f"pcm_gain_8C_{k}_min") for k in ("pcm_3kg", "pcm_6kg")}
BIAS = {k: kn(f"forecast_bias_8C_{k}_min") for k in ("no_pcm", "pcm_3kg", "pcm_6kg")}
COVER = {k: round(kn(f"forecast_band_coverage_8C_{k}") * 16) for k in ("no_pcm", "pcm_3kg", "pcm_6kg")}
WORST6 = kn("forecast_worst_optimistic_8C_pcm_6kg_min")
FA_UB = kn("false_alarms_rules_test_ub95_per_7d")
FA_N = int(kn("false_alarms_rules_test"))
FA_DAYS = int(kn("false_alarms_test_days"))
PEAK_SIM = kn("restart_peak_simultaneous_A")
PEAK_STAG = kn("restart_peak_staggered_A")
PEAK_RED = kn("restart_peak_reduction_pct")
PAYBACK_LO = kn("impact_twin_room_payback_months_low")
PAYBACK_HI = kn("impact_twin_room_payback_months_high")
KWH = kn("impact_twin_room_energy_saved_kWh_per_year")
CO2_LO = kn("impact_twin_room_co2_avoided_kg_per_year_low")
CO2_HI = kn("impact_twin_room_co2_avoided_kg_per_year_high")
TND_LO = kn("impact_twin_room_cost_saved_TND_per_year_low")
TND_HI = kn("impact_twin_room_cost_saved_TND_per_year_high")
BREAK_EVEN = kn("break_even_stock_value_TND")
RMSE_LO = kn("bench_fit_rmse_nopcm_min_C")
RMSE_HI = kn("bench_fit_rmse_nopcm_max_C")
N_CURVES = int(kn("bench_curves_fitted"))

DET = []  # (label, 12:00, 00:00, median delay text)
for key, label in (("fouled_condenser", "Fouled condenser"), ("door_open", "Door left open"),
                   ("power_cut", "Power cut"), ("refrigerant_leak", "Refrigerant leak")):
    d = kn(f"detection_delay_median_h_rules_{key}")
    delay = f"{d * 60:.0f} min" if d < 1 else f"{d:.1f} h"
    DET.append((label, kn(f"detection_rules_{key}_onset_12h_label"),
                kn(f"detection_rules_{key}_onset_24h_label"), delay))

# Honesty guards: the deck's wording depends on these facts.
assert COVER["pcm_6kg"] == 11 and COVER["no_pcm"] == 15, COVER
assert kn("detection_rules_refrigerant_leak_onset_24h_label") == "0/20"
assert PAYBACK_LO >= 24.0, PAYBACK_LO


# ---------------------------------------------------------------- helpers
def new_slide(prs, bg=FROST):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    fill = s.background.fill
    fill.solid()
    fill.fore_color.rgb = bg
    return s


def text(slide, x, y, w, h, paras, size=20, color=INK, bold=False, align=PP_ALIGN.LEFT,
         anchor=MSO_ANCHOR.TOP, space_after=0, line=None, name=None):
    """paras: str | list of (str | list of runs); a run is (text, {size,color,bold})."""
    tb = slide.shapes.add_textbox(x, y, w, h)
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    if isinstance(paras, str):
        paras = [paras]
    for i, p in enumerate(paras):
        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        para.alignment = align
        if space_after:
            para.space_after = Pt(space_after)
        if line:
            para.line_spacing = line
        runs = [(p, {})] if isinstance(p, str) else p
        for rt, opt in runs:
            r = para.add_run()
            r.text = rt
            f = r.font
            is_bold = opt.get("bold", bold)
            f.name = FONT_BOLD if is_bold else FONT
            f.size = Pt(opt.get("size", size))
            f.bold = False  # weight comes from the face (Segoe UI Semibold), like Plex 600 on the web
            f.italic = False
            f.color.rgb = opt.get("color", color)
    return tb


def rect(slide, x, y, w, h, fill, rounded=False, name=None):
    shp = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE,
                                 x, y, w, h)
    if rounded:
        shp.adjustments[0] = 0.06
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    shp.line.fill.background()
    shp.shadow.inherit = False
    if name:
        shp.name = name
    return shp


def chrome(slide, n, total, dark=False):
    """Header like the web view: wordmark left, slide number right."""
    c1 = WHITE if dark else INK
    c2 = MIST if dark else STEEL
    text(slide, MX, Inches(0.38), Inches(5), Inches(0.35), "Cold-Room Guardian", size=18,
         color=c1, bold=True, name="Wordmark")
    text(slide, W - MX - Inches(2), Inches(0.38), Inches(2), Inches(0.35), f"{n:02d} / {total:02d}",
         size=18, color=c2, align=PP_ALIGN.RIGHT, name="Slide number")


def title(slide, t, dark=False, y=Inches(0.95), size=32):
    return text(slide, MX, y, CW, Inches(0.7), t, size=size, bold=True,
                color=WHITE if dark else INK, name="Title")


def label(slide, x, y, w, t, color=STEEL):
    return text(slide, x, y, w, Inches(0.35), t, size=18, bold=True, color=color)


def notes(slide, t):
    slide.notes_slide.notes_text_frame.text = t.strip()


# ---------------------------------------------------------------- slides
def build():
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    prs.core_properties.title = "Cold-Room Guardian"
    prs.core_properties.author = "Team 7ARA YAGHORT"
    prs.core_properties.last_modified_by = "Team 7ARA YAGHORT"
    prs.core_properties.subject = "TSYP14 IEEE IAS Technical Challenge, pitch"
    TOTAL = 14
    n = 0

    # 1 ---------------------------------------------------------------- title
    n += 1
    s = new_slide(prs, INK)
    text(s, MX, Inches(0.6), Inches(9), Inches(0.4),
         "TSYP14  ·  IEEE IAS Technical Challenge  ·  Resilient Industrial Systems",
         size=18, color=MIST)
    text(s, MX, Inches(2.05), Inches(8.2), Inches(1.1), "Cold-Room Guardian", size=58,
         bold=True, color=WHITE, name="Title")
    text(s, MX, Inches(3.3), Inches(7.4), Inches(1.4),
         "During a power cut, it tells the owner how long the food stays safe.",
         size=28, color=ICE, line=1.1)
    # product echo: the big "food safe until" time of the live view
    text(s, Inches(8.9), Inches(2.0), Inches(3.7), Inches(1.4), "05:29", size=96, bold=True,
         color=WHITE, align=PP_ALIGN.RIGHT)
    text(s, Inches(8.9), Inches(3.45), Inches(3.7), Inches(0.4), "food safe until", size=22,
         color=ICE, align=PP_ALIGN.RIGHT)
    # the safe-time bar of the live view
    bar_y = Inches(4.75)
    rect(s, MX, bar_y, CW, Inches(0.42), RGBColor(0x24, 0x36, 0x47), name="Scale track")
    rect(s, MX, bar_y, Inches(10.1), Inches(0.42), COLD, name="Scale safe part")
    rect(s, MX + Inches(1.6), bar_y - Inches(0.08), Inches(0.07), Inches(0.58), WHITE, name="Now marker")
    text(s, MX + Inches(0.15), bar_y + Inches(0.06), Inches(3), Inches(0.32), "food safe", size=18,
         color=WHITE)
    text(s, MX, bar_y + Inches(0.55), Inches(3), Inches(0.35), "02:30  cut", size=18, color=MIST)
    text(s, MX + Inches(10.1) - Inches(3), bar_y + Inches(0.55), Inches(3), Inches(0.35),
         "food at 8 °C", size=18, color=MIST, align=PP_ALIGN.RIGHT)
    text(s, MX, Inches(6.55), CW, Inches(0.4), "Team 7ARA YAGHORT", size=20, bold=True, color=WHITE)
    notes(s, """
[0:00-0:15]
Good morning. We are team 7ARA YAGHORT.
When the power goes off in a cold room, the owner has one question: how long is my food still safe?
Cold-Room Guardian answers it.
""")

    # 2 ---------------------------------------------------------------- problem
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "Summer 2026 cuts put food cold rooms at risk")
    cols = [("+30 %", "electricity demand above normal at the 13:00-17:00 peak"),
            ("> 50 M", "TND of direct losses from the cuts, one economist's estimate"),
            ("70 %", "of restaurants affected, says their trade chamber")]
    cw = (CW - 2 * Inches(0.5)) / 3
    for i, (big, small) in enumerate(cols):
        x = MX + i * (cw + Inches(0.5))
        text(s, x, Inches(1.95), cw, Inches(1.1), big, size=60, bold=True, color=COLD)
        text(s, x, Inches(3.1), cw, Inches(0.9), small, size=20, color=INK, line=1.05)
    rect(s, MX, Inches(4.3), CW, Inches(1.85), ICE, rounded=True, name="Regulation panel")
    text(s, MX + Inches(0.35), Inches(4.5), CW - Inches(0.7), Inches(1.5), [
        [("The law already asks for automatic recorders. ", {"bold": True}),
         ("Tunisian meat establishments must run automatic temperature recorders in "
          "frozen-storage rooms above 10 m³ and keep the records one year (arrêté of 4 Jan 2013, Art. 24).", {})],
        [("In practice: a thermometer and a paper log.", {"bold": True, "color": FOOD})],
    ], size=20, space_after=6, line=1.05)
    text(s, MX, Inches(6.5), CW, Inches(0.7),
         "Sources: La Presse, 16 and 17 Jul 2026; Mosaïque FM, 27 Jul 2026; JORT 2013. "
         "No published figure exists for food lost in cold rooms, so we claim none.",
         size=18, color=STEEL)
    notes(s, """
[0:15-0:45]
Summer 2026. STEG ran unannounced cuts across the country, with demand about thirty percent above normal in the afternoon peak.
One economist put the direct losses above fifty million dinars, and seventy percent of restaurants were hit.
Dairies, pastry shops and fish processors keep their stock in walk-in cold rooms.
And the law already asks meat establishments for automatic temperature recorders, with records kept for a year. In practice, we see a thermometer and a paper log.
""")

    # 3 ---------------------------------------------------------------- AS-IS
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "Watched by hand, with four hidden bottlenecks")
    steps = [("Operation", "Thermometer read 2 to 3 times a day, paper log",
              "B1", "No continuous record, no compressor data"),
             ("Maintenance", "Repair after the breakdown, by phone call",
              "B2", "Fouling and leaks hide while energy use climbs"),
             ("Power cut", "No information. Staff open the door to check",
              "B3", "Safe time unknown: food risked or thrown away"),
             ("Power back", "Every compressor restarts at the same moment",
              "B4", "Inrush peak just when the grid is weakest")]
    gap = Inches(0.35)
    cw = (CW - 3 * gap) / 4
    for i, (stage, asis, b, bott) in enumerate(steps):
        x = MX + i * (cw + gap)
        label(s, x, Inches(1.95), cw, stage)
        text(s, x, Inches(2.4), cw, Inches(1.1), asis, size=20, line=1.05)
        if i < 3:
            text(s, x + cw + Inches(0.02), Inches(1.88), gap, Inches(0.5), "›", size=30,
                 color=STEEL, align=PP_ALIGN.CENTER)
        rect(s, x, Inches(3.65), cw, Inches(2.45), ICE, rounded=True, name=f"Bottleneck {b}")
        text(s, x + Inches(0.25), Inches(3.8), cw - Inches(0.5), Inches(0.7), b, size=36,
             bold=True, color=COLD)
        text(s, x + Inches(0.25), Inches(4.5), cw - Inches(0.5), Inches(1.5), bott, size=20,
             color=INK, line=1.05)
    text(s, MX, Inches(6.4), CW, Inches(0.7),
         "Constraints: circuit and controller untouched (EN 378) · about 150 TND · band 2-4 °C, "
         "food limit 8 °C · cuts unannounced · no refrigeration expert on site",
         size=18, color=STEEL)
    notes(s, """
[0:45-1:15]
Here is the process today.
Someone reads a thermometer two or three times a day. Nobody watches the compressor, so a dirty condenser or a leak stays hidden until the breakdown.
During a cut nobody knows the safe time, so staff open the door to check, which warms the room, or they throw the stock away.
And when the power returns, every compressor starts at once, just when the grid is weakest.
Four bottlenecks, B1 to B4.
""")

    # 4 ---------------------------------------------------------------- state of the art
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "No one forecasts the food's safe time today")
    lw = Inches(5.6)
    rows = [("Cloud loggers", "Testo Saveris 2, Monnit: air temperature, threshold alarms, HACCP record"),
            ("Controller supervision", "Danfoss Alsense, Copeland: diagnostics, only on the maker's own controllers"),
            ("Patents", "One function each: restart delay, leak alarm, ice packs in a cabinet")]
    y = Inches(1.95)
    for head, body in rows:
        label(s, MX, y, lw, head)
        text(s, MX, y + Inches(0.42), lw, Inches(1.0), body, size=20, line=1.05)
        y += Inches(1.5)
    px = MX + lw + Inches(0.5)
    pw = CW - lw - Inches(0.5)
    rect(s, px, Inches(1.9), pw, Inches(4.5), ICE, rounded=True, name="Prior art panel")
    text(s, px + Inches(0.35), Inches(2.1), pw - Inches(0.7), Inches(1.5), [
        [("Closest prior art: US 8,033,134 B2", {"bold": True})],
        [("A new battery-backed fridge that shows the time before its compartment "
          "turns critical. No accuracy reported. Expired.", {})],
    ], size=20, space_after=4, line=1.05)
    label(s, px + Inches(0.35), Inches(3.75), pw - Inches(0.7), "The gap", color=COLD)
    text(s, px + Inches(0.35), Inches(4.2), pw - Inches(0.7), Inches(2.0),
         "No product forecasts the food's safe time on an existing room, with a tested bound.",
         size=24, bold=True, line=1.05)
    text(s, MX, Inches(6.55), CW, Inches(0.4),
         "Standards: EN 12830 recorders · Codex HACCP · ISO 22000 · EN 378 (circuit not touched)",
         size=18, color=STEEL)
    notes(s, """
[1:15-1:40]
Cloud loggers record the air and raise a threshold alarm. Controller makers' supervision needs their own controllers. Patents each cover one function.
The closest, a Whirlpool patent, is a new battery-backed fridge that displays the time before its compartment turns critical.
No product forecasts the food's safe time on a room that already exists, with a tested bound. That is our gap.
(If asked: patent US 9,651,286 from Copeland, current-based charge estimation, is still active to 2030; it needs a liquid-line probe on the circuit.)
""")

    # 5 ---------------------------------------------------------------- alternatives
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "The retrofit wins: 4.30 against 3.15 and 2.55")
    alts = [("A", "Cloud logger and manual procedures", "3.15",
             "Records and can be certified (EN 12830)", "Blind to the compressor; silent in a cut, its router loses power too"),
            ("B", "Controller or BMS replacement", "2.55",
             "The most capable", "Replaces the controller, needs a technician, no public price"),
            ("C", "ESP32 retrofit guardian (ours)", "4.30",
             "Faults, food forecast, ice buffer, HACCP log, alerts", "Not certified; ice covers hours, not days")]
    gap = Inches(0.4)
    cw = (CW - 2 * gap) / 3
    for i, (k, name, score, pro, con) in enumerate(alts):
        x = MX + i * (cw + gap)
        ours = k == "C"
        bg = COLD if ours else ICE
        c1 = WHITE if ours else INK
        c2 = ICE if ours else STEEL
        rect(s, x, Inches(2.05), cw, Inches(4.05), bg, rounded=True, name=f"Alternative {k}")
        text(s, x + Inches(0.3), Inches(2.25), cw - Inches(0.6), Inches(0.8),
             [[(f"{k}  ", {"bold": True, "color": c2}), (name, {"bold": True})]], size=20, color=c1, line=1.05)
        text(s, x + Inches(0.3), Inches(3.0), cw - Inches(0.6), Inches(1.0), score, size=60,
             bold=True, color=c1)
        text(s, x + Inches(0.3), Inches(4.15), cw - Inches(0.6), Inches(1.9),
             [[("+  ", {"bold": True}), (pro, {})], [("−  ", {"bold": True}), (con, {})]],
             size=18, color=c1, space_after=6, line=1.05)
    text(s, MX, Inches(6.35), CW, Inches(0.8),
         "Weights (team judgement): cost 0.25 · food safety 0.25 · retrofit 0.15 · fault detection 0.15 · "
         "energy and grid 0.10 · maintainability 0.10. Inside C, ice packs beat a UPS on cost per kWh stored.",
         size=18, color=STEEL)
    notes(s, """
[1:40-2:05]
Three options. A cloud logger is cheap and certifiable, but blind to the compressor and silent during a cut: its router loses power too.
Replacing the controller does everything, but needs a technician and has no public price.
Our clamp-on retrofit scores 4.30, against 3.15 and 2.55. And inside it, ice packs beat a UPS, which costs five to over twenty times more per kilowatt-hour stored.
(If asked: moving any single weight by 0.05 shifts the gap by at most 0.25; only making EN 12830 certification a pass-or-fail gate flips the ranking.)
""")

    # 6 ---------------------------------------------------------------- solution
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "One box beside the room: sense, analyse, alert")
    lw = Inches(6.3)
    steps = [("Sense", "Air, evaporator, condenser and outside probes; door; mains; current clamp"),
             ("Analyse", "Fault rules on compressor cycles, food safe-time forecast, daily HACCP log"),
             ("Alert", "Live web view and Telegram; a relay staggers the restart after a cut")]
    y = Inches(1.85)
    for i, (h, b) in enumerate(steps, 1):
        text(s, MX, y, Inches(0.7), Inches(0.7), f"{i}", size=40, bold=True, color=COLD)
        label(s, MX + Inches(0.8), y + Inches(0.05), lw - Inches(0.8), h, color=INK)
        text(s, MX + Inches(0.8), y + Inches(0.47), lw - Inches(0.8), Inches(1.0), b, size=20, line=1.05)
        y += Inches(1.58)
    text(s, MX, Inches(6.55), lw, Inches(0.7),
         [[("100-150 TND ", {"bold": True, "color": INK}), ("of parts (project brief) · refrigerant circuit never touched", {})]],
         size=18, color=STEEL)
    # schematic thumbnail in a white card
    cx = MX + lw + Inches(0.4)
    cwid = CW - lw - Inches(0.4)
    rect(s, cx, Inches(1.95), cwid, Inches(4.9), WHITE, rounded=True, name="Schematic card")
    img_w = cwid - Inches(0.4)
    img_h = Emu(int(img_w * 2117 / 2671))
    s.shapes.add_picture(str(ROOT / "docs" / "figures" / "schematic.png"), cx + Inches(0.2),
                         Inches(2.1), img_w, img_h).name = "ESP32 front-end schematic"
    text(s, cx + Inches(0.2), Inches(2.1) + img_h + Inches(0.1), img_w, Inches(0.4),
         "ESP32 DevKitC front-end", size=18, color=STEEL, align=PP_ALIGN.CENTER)
    notes(s, """
[2:05-2:25]
So this is the box. It senses: four temperature probes, a door contact, a mains sense and a current clamp on the compressor cable.
It analyses: fault rules on the compressor cycles, the food safe-time forecast, and the HACCP log.
And it alerts: a live web view, Telegram, and a relay that staggers the restart when the power comes back.
100 to 150 dinars of parts, and the refrigerant circuit is never touched.
""")

    # 7 ---------------------------------------------------------------- Wokwi evidence
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "The same firmware runs on a simulated ESP32 in Wokwi")
    img_h = Inches(4.45)
    img_w = Emu(int(img_h * 2122 / 990))
    ix = Emu(int((W - img_w) / 2))
    s.shapes.add_picture(str(ROOT / "docs" / "figures" / "wokwi_sim_wide.png"), ix, Inches(1.85),
                         img_w, img_h).name = "Wokwi simulation of the ESP32 circuit"
    text(s, MX, Inches(6.5), CW, Inches(0.5),
         "Proof of concept in simulation, end to end: boot, 4 probes and MQTT checked in Wokwi; the room is our digital twin",
         size=18, color=STEEL)
    notes(s, """
[2:25-2:40]
And this is not a drawing. The same firmware, with the same pins, compiles and runs on a simulated ESP32 in Wokwi: four probes, door and mains inputs, the current input, publishing over MQTT.
Our proof of concept is simulation only, from the sensors to the alerts. Here is what it does during a power cut.
""")

    # 8 ---------------------------------------------------------------- demo video
    n += 1
    s = new_slide(prs, INK)
    chrome(s, n, TOTAL, dark=True)
    text(s, MX, Inches(0.85), CW, Inches(0.6), "A power cut, from the owner's side", size=30,
         bold=True, color=WHITE, name="Title")
    vh = Inches(4.95)
    vw = Emu(int(vh * 16 / 9))
    vx = Emu(int((W - vw) / 2))
    vy = Inches(1.6)
    s.shapes.add_picture(str(ROOT / "docs" / "figures" / "ui_power_cut.png"), vx, vy, vw, vh).name = \
        "Poster frame: live view during a power cut"
    ph = rect(s, vx, vy, vw, vh, INK, name="Video placeholder (Insert > Video here)")
    clr = ph.fill._xPr.find(qn("a:solidFill"))[0]
    clr.append(clr.makeelement(qn("a:alpha"), {"val": "72000"}))
    ph.line.color.rgb = ICE
    ph.line.width = Pt(1.5)
    text(s, vx, vy + vh / 2 - Inches(0.35), vw, Inches(0.7), "Demo video (≈90 s)", size=32,
         bold=True, color=WHITE, align=PP_ALIGN.CENTER, name="Video label")
    text(s, MX, vy + vh + Inches(0.2), CW, Inches(0.5),
         "What to watch: power cut  →  food safe-until countdown  →  Telegram alert  →  power back",
         size=20, color=ICE, align=PP_ALIGN.CENTER, name="What to watch")
    notes(s, """
[2:40-4:20]
Before: "Ninety seconds, recorded on our digital twin. Watch the time at the top." Click: start video.
During the video, stay silent; the captions carry it. At most one line: "The air climbs fast; the food lags behind. We count down on the food."
After the video (10 s): "So the owner gets one time, food safe until 05:29, on the screen and on the phone, without opening the door. That time is the lower end of a range, and the range is what we validated."
If the video fails: stay on this slide, narrate the poster frame in 30 s, move on.
Production: Insert > Video > This Device, size it to the frame, Playback > Start: When Clicked On; then delete the placeholder and its label.
""")

    # 9 ---------------------------------------------------------------- detection
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, f"3 faults caught every time; 0 false alarms in {FA_DAYS} days")
    text(s, MX, Inches(1.7), CW, Inches(0.75),
         "Digital twin of a small walk-in room, Tunis August climate, 20 seeded runs per fault and onset; "
         "model form checked against published data.",
         size=18, color=STEEL, line=1.05)
    tx = MX
    TW = Inches(7.9)
    colx = [tx, tx + Inches(2.75), tx + Inches(4.35), tx + Inches(5.95)]
    colw = [Inches(2.7), Inches(1.55), Inches(1.55), Inches(1.95)]
    heads = ["Fault, 20 runs each", "Starts 12:00", "Starts 00:00", "Median delay"]
    ty = Inches(2.75)
    for x, w_, h_ in zip(colx, colw, heads):
        text(s, x, ty, w_, Inches(0.4), h_, size=18, bold=True, color=STEEL,
             align=PP_ALIGN.LEFT if x == tx else PP_ALIGN.RIGHT)
    ty += Inches(0.55)
    for lab, a, b, d in DET:
        rect(s, tx, ty - Inches(0.08), TW, Emu(9525), RGBColor(0xC8, 0xD0, 0xD8))
        miss = b == "0/20"
        vals = [lab, a, b, d]
        for j, (x, w_, v) in enumerate(zip(colx, colw, vals)):
            text(s, x, ty, w_, Inches(0.5), v, size=24 if j else 22, bold=j in (1, 2),
                 color=AMBER if (miss and j == 2) else INK,
                 align=PP_ALIGN.LEFT if j == 0 else PP_ALIGN.RIGHT)
        ty += Inches(0.72)
    text(s, tx, ty + Inches(0.05), TW, Inches(0.8),
         "A leak that starts at night hides in the normal summer variability for 36 h; "
         "with a 48 h window the rules find 20/20 (sensitivity check).",
         size=18, color=AMBER, line=1.05)
    # false alarms
    fx = MX + TW + Inches(0.45)
    fw = CW - TW - Inches(0.45)
    rect(s, fx, Inches(2.65), fw, Inches(3.85), ICE, rounded=True, name="False alarm panel")
    label(s, fx + Inches(0.35), Inches(2.85), fw - Inches(0.7), "False alarms")
    text(s, fx + Inches(0.35), Inches(3.2), fw - Inches(0.7), Inches(1.3), str(FA_N), size=96,
         bold=True, color=COLD)
    text(s, fx + Inches(0.35), Inches(4.6), fw - Inches(0.7), Inches(1.8),
         [f"in {FA_DAYS} fresh normal days",
          [(f"95 % upper bound: {FA_UB:.2f} per 7 days", {"bold": True})]],
         size=20, space_after=6, line=1.05)
    notes(s, f"""
[4:20-4:50]
Does it work? We tested it on a digital twin of a small walk-in room in a Tunis August climate.
In 160 seeded fault runs, a fouled condenser, an open door and a power cut were caught every time.
A refrigerant leak was caught in 19 of 20 runs starting at noon, but in none of 20 starting at midnight: at night it hides in the normal summer variability.
And in {FA_DAYS} fresh normal days: zero false alarms, upper bound {FA_UB:.2f} per week.
""")

    # 10 --------------------------------------------------------------- safe time
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, f"Ice adds up to {f0(GAIN['pcm_6kg'])} min; the forecast errs by minutes")
    text(s, MX, Inches(1.9), Inches(6.4), Inches(0.4),
         "Minutes until the food reaches 8 °C, mean of 16 cuts", size=18, bold=True, color=STEEL)
    cd = CategoryChartData()
    cd.categories = ["No ice", "3 kg ice", "6 kg ice"]
    cd.add_series("Food time to 8 °C (min)", [round(SAFE[k]) for k in ("no_pcm", "pcm_3kg", "pcm_6kg")])
    gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, MX, Inches(2.35), Inches(6.2),
                            Inches(4.35), cd)
    gf.name = "Food safe time per ice load"
    ch = gf.chart
    ch.has_legend = False
    ch.has_title = False
    ch.font.name = FONT
    ch.font.size = Pt(18)
    ch.font.color.rgb = STEEL
    plot = ch.plots[0]
    plot.gap_width = 70
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.number_format = '0'
    dl.number_format_is_linked = False
    dl.position = XL_LABEL_POSITION.OUTSIDE_END
    dl.font.size = Pt(28)
    dl.font.bold = False
    dl.font.color.rgb = INK
    dl.font.name = FONT_BOLD
    ser = plot.series[0]
    for i, col in enumerate((RGBColor(0x9F, 0xB4, 0xC4), COLD, FOOD)):
        pt = ser.points[i]
        pt.format.fill.solid()
        pt.format.fill.fore_color.rgb = col
        pt.format.line.fill.background()
    va = ch.value_axis
    va.visible = False
    va.has_major_gridlines = False
    va.maximum_scale = 260
    va.minimum_scale = 0
    ca = ch.category_axis
    ca.tick_labels.font.size = Pt(20)
    ca.tick_labels.font.color.rgb = INK
    ca.tick_labels.font.name = FONT
    ca.format.line.color.rgb = RGBColor(0xC8, 0xD0, 0xD8)
    # forecast quality table
    rx = MX + Inches(6.75)
    rw = CW - Inches(6.75)
    text(s, rx, Inches(1.9), rw, Inches(0.4), "Forecast to 8 °C, same 16 cuts", size=18, bold=True, color=STEEL)
    hx = [rx, rx + Inches(1.75), rx + Inches(3.75)]
    hw = [Inches(1.7), Inches(1.95), rw - Inches(3.75)]
    for x, w_, h_ in zip(hx, hw, ["Ice", "Optimistic by", "Band held"]):
        text(s, x, Inches(2.5), w_, Inches(0.4), h_, size=18, bold=True, color=STEEL,
             align=PP_ALIGN.LEFT if x == rx else PP_ALIGN.RIGHT)
    yy = Inches(3.05)
    for k, lab in (("no_pcm", "None"), ("pcm_3kg", "3 kg"), ("pcm_6kg", "6 kg")):
        rect(s, rx, yy - Inches(0.08), rw, Emu(9525), RGBColor(0xC8, 0xD0, 0xD8))
        low = COVER[k] < 15
        for j, (x, w_, v) in enumerate(zip(hx, hw, [lab, f"{f1(BIAS[k])} min", f"{COVER[k]}/16"])):
            text(s, x, yy, w_, Inches(0.5), v, size=24 if j else 22, bold=j == 2,
                 color=AMBER if (low and j == 2) else INK,
                 align=PP_ALIGN.LEFT if j == 0 else PP_ALIGN.RIGHT)
        yy += Inches(0.7)
    text(s, rx, yy + Inches(0.05), rw, Inches(1.6), [
        "The owner sees the lower end of the band. Target 0.90: the 6 kg band misses it "
        f"(worst miss {f1(WORST6)} min).",
        f"Model form fits {N_CURVES} published warming curves, RMSE {RMSE_LO:.2f}-{RMSE_HI:.2f} °C without ice.",
    ], size=18, color=STEEL, space_after=8, line=1.05)
    notes(s, f"""
[4:50-5:15]
Without ice, the food reaches 8 degrees {f0(SAFE['no_pcm'])} minutes after a cut. Three kilograms of ice add {f0(GAIN['pcm_3kg'])} minutes; six add {f0(GAIN['pcm_6kg'])}.
Our forecast is slightly optimistic, by {f1(BIAS['no_pcm'])} to {f1(BIAS['pcm_6kg'])} minutes on average, so the owner sees the lower end of a band.
That band held in 15 of 16 cuts without ice and with 3 kilograms, but only 11 of 16 with 6, below our 90 percent target.
The model form fits {N_CURVES} published warming curves, within {RMSE_LO:.2f} to {RMSE_HI:.2f} degrees without ice.
""")

    # 11 --------------------------------------------------------------- impact
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "Impact per room: food, grid peak and energy")
    cols = [("Technical", f"+{f0(GAIN['pcm_6kg'])} min", "food safe time with 6 kg of ice",
             f"Restart peak, 4 rooms: {f1(PEAK_SIM)} A → {f1(PEAK_STAG)} A (−{f0(PEAK_RED)} %)"),
            ("Economic", f"{f0(BREAK_EVEN)} TND", "one avoided stock loss pays for the box",
             f"Energy alone: ≤ {f0(TND_LO)}-{f0(TND_HI)} TND a year, payback at least about "
             f"{f0(PAYBACK_LO)} months ({f1(PAYBACK_LO)}-{f1(PAYBACK_HI)})"),
            ("Environmental", f"≤ {f0(CO2_HI)} kg", "CO₂ a year, by catching a fouled condenser early",
             f"≤ {f0(KWH)} kWh a year; {f0(CO2_LO)}-{f0(CO2_HI)} kg by grid factor; upper bounds")]
    gap = Inches(0.4)
    cw = (CW - 2 * gap) / 3
    for i, (lab, big, sub, small) in enumerate(cols):
        x = MX + i * (cw + gap)
        label(s, x, Inches(1.95), cw, lab)
        text(s, x, Inches(2.4), cw, Inches(1.2), big, size=58, bold=True, color=COLD)
        text(s, x, Inches(3.65), cw, Inches(0.9), sub, size=22, bold=True, line=1.05)
        rect(s, x, Inches(4.75), cw, Inches(1.5), ICE, rounded=True)
        text(s, x + Inches(0.25), Inches(4.92), cw - Inches(0.5), Inches(1.2), small, size=18,
             color=INK, line=1.05)
    text(s, MX, Inches(6.55), CW, Inches(0.4),
         "Twin room, STEG low-voltage tariff 0.333-0.391 TND/kWh, grid 0.404-0.468 kg CO₂/kWh, device 150 TND",
         size=18, color=STEEL)
    notes(s, f"""
[5:15-5:45]
Impact for one room. Technical: up to {f0(GAIN['pcm_6kg'])} extra minutes of safe food, and the staggered restart cuts the peak of four rooms from {f0(PEAK_SIM)} to {f0(PEAK_STAG)} amps.
Economic: one avoided loss of stock worth {f0(BREAK_EVEN)} dinars pays for the box. On energy alone, the payback is at least about {f0(PAYBACK_LO)} months, because our saving is an upper bound.
Environmental: catching a fouled condenser early saves up to {f0(KWH)} kilowatt-hours and {f0(CO2_HI)} kilograms of CO2 a year, again an upper bound.
""")

    # 12 --------------------------------------------------------------- why we win
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "What is new: four differences from the closest patent")
    text(s, MX, Inches(1.7), CW, Inches(0.45),
         "Closest prior art: US 8,033,134 B2, a new battery-backed fridge; no accuracy reported",
         size=18, color=STEEL)
    diffs = [("Clamps onto an existing room", "Refrigerant circuit and controller untouched (EN 378); the patent is a new appliance"),
             ("Forecasts the food, not the air", "A virtual food probe: the air reaches 8 °C long before the food does"),
             ("Learns from its own cycles", "Fitted on the compressor cycles before the cut, no expert set-up on site"),
             ("Shows a tested lower bound", f"Band held 15/16 cuts without ice, {COVER['pcm_6kg']}/16 with 6 kg; the owner sees its lower end")]
    gap = Inches(0.4)
    cw = (CW - gap) / 2
    ch_ = Inches(2.05)
    for i, (h, b) in enumerate(diffs):
        x = MX + (i % 2) * (cw + gap)
        y = Inches(2.35) + (i // 2) * (ch_ + Inches(0.3))
        rect(s, x, y, cw, ch_, ICE, rounded=True, name=f"Difference {i + 1}")
        text(s, x + Inches(0.3), y + Inches(0.2), Inches(0.8), Inches(1.0), str(i + 1), size=48,
             bold=True, color=COLD)
        text(s, x + Inches(1.15), y + Inches(0.28), cw - Inches(1.45), Inches(0.6), h, size=22,
             bold=True, line=1.0)
        text(s, x + Inches(1.15), y + Inches(1.0), cw - Inches(1.45), Inches(1.0), b, size=18,
             color=INK, line=1.05)
    notes(s, f"""
[5:45-6:05]
What is new? Against the closest patent, four things.
One, we clamp onto a room that already exists; the patent is a new fridge.
Two, we forecast the food, not the air.
Three, we learn the room from its own compressor cycles, so nobody has to configure a thermal model.
Four, we show a tested lower bound, and we say where it holds: 15 of 16 cuts without ice, {COVER['pcm_6kg']} of 16 with six kilograms.
""")

    # 12 --------------------------------------------------------------- limits and path
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "Not proven yet, and the path to a pilot")
    lw = Inches(5.6)
    label(s, MX, Inches(2.1), lw, "Open limits", color=AMBER)
    lims = ["Twin not calibrated on a real walk-in room; 2 values below published ranges",
            "Night-time leak missed within 36 h (0/20)",
            "6 kg forecast band held 11/16, under its 0.90 target",
            "Wokwi: boot, probes, MQTT checked; event checks not run yet",
            "Not certified to EN 12830"]
    text(s, MX, Inches(2.6), lw, Inches(4.0), lims, size=20, space_after=12, line=1.05)
    px = MX + lw + Inches(0.6)
    pw = CW - lw - Inches(0.6)
    rect(s, px, Inches(1.95), pw, Inches(4.75), ICE, rounded=True, name="Path panel")
    label(s, px + Inches(0.35), Inches(2.15), pw - Inches(0.7), "Path to deployment", color=COLD)
    path = ["Bench box with seeded faults and a food-simulant probe",
            "Forecast margins refitted on measured cuts",
            "Night-time leak indicator, iced-evaporator fault",
            "Pilot in one SME walk-in room",
            "EN 12830 certification; install by a qualified electrician"]
    yy = Inches(2.7)
    for i, p in enumerate(path, 1):
        text(s, px + Inches(0.35), yy, Inches(0.5), Inches(0.5), str(i), size=24, bold=True, color=COLD)
        text(s, px + Inches(0.9), yy + Inches(0.02), pw - Inches(1.25), Inches(0.8), p, size=20, line=1.05)
        yy += Inches(0.78)
    notes(s, """
[6:05-6:20]
Not proven yet: the twin is not calibrated on a real room, the night-time leak, and the 6 kilogram band.
The path: a bench box with seeded faults and a food-simulant probe, margins refitted on measured cuts, a pilot in one SME cold room, then EN 12830 certification.
""")

    # 13 --------------------------------------------------------------- close
    n += 1
    s = new_slide(prs, INK)
    text(s, MX, Inches(2.2), Inches(11.5), Inches(2.0),
         "Know how long the food is safe, without opening the door.", size=48, bold=True,
         color=WHITE, line=1.05, name="Title")
    text(s, MX, Inches(4.45), CW, Inches(0.5), "Cold-Room Guardian", size=24, bold=True, color=ICE)
    text(s, MX, Inches(4.95), CW, Inches(0.5),
         "Retrofit ESP32 monitor · food safe-time forecast · fault rules · HACCP log · alerts",
         size=20, color=MIST)
    text(s, MX, Inches(6.55), Inches(6), Inches(0.4), "Team 7ARA YAGHORT", size=20, bold=True, color=WHITE)
    text(s, W - MX - Inches(5), Inches(6.55), Inches(5), Inches(0.4), "Thank you. Questions welcome.",
         size=20, color=ICE, align=PP_ALIGN.RIGHT)
    notes(s, """
[6:20-6:30]
Cold-Room Guardian: know how long the food is safe, without opening the door. Thank you; we are happy to take your questions.
""")

    assert n == TOTAL
    # ---------------------------------------------------------------- appendix (Q&A backup)
    def appendix(k, t):
        sl = new_slide(prs)
        text(sl, MX, Inches(0.38), Inches(5), Inches(0.35), "Cold-Room Guardian", size=18,
             color=INK, bold=True, name="Wordmark")
        text(sl, W - MX - Inches(3), Inches(0.38), Inches(3), Inches(0.35), f"Appendix {k}",
             size=18, color=STEEL, align=PP_ALIGN.RIGHT, name="Slide number")
        title(sl, t, size=30)
        return sl

    def grid(sl, x, y, widths, rows, head_color=STEEL, row_h=Inches(0.55), size=20):
        for r, row in enumerate(rows):
            xx = x
            if r:
                rect(sl, x, y - Inches(0.07), sum(widths, Emu(0)), Emu(9525), RGBColor(0xC8, 0xD0, 0xD8))
            for j, (w_, v) in enumerate(zip(widths, row)):
                col = INK
                if isinstance(v, tuple):
                    v, col = v
                text(sl, xx, y, w_, row_h, v, size=18 if r == 0 else size, bold=r == 0 or j == 0 and False,
                     color=head_color if r == 0 else col, align=PP_ALIGN.LEFT if j == 0 else PP_ALIGN.RIGHT)
                xx += w_
            y += row_h
        return y

    det = {(r["onset"], r["fault"], r["method"]): r["detected"] for r in table("table_detection.csv")
           if r["role"] == "headline (36 h window), per onset"}
    sens = {(r["onset"], r["method"]): r["detected"] for r in table("table_detection.csv")
            if r["role"].startswith("sensitivity: 48 h")}

    # A1 detection
    s = appendix("A1", "Simple rules out-detect an Isolation Forest")
    rows = [["Fault (36 h window)", "Rules 12:00", "Rules 00:00", "Forest 12:00", "Forest 00:00"]]
    for key, lab in (("fouled_condenser", "Fouled condenser"), ("door_open", "Door left open"),
                     ("power_cut", "Power cut"), ("refrigerant_leak", "Refrigerant leak")):
        rows.append([lab] + [(det[(o, key, m)], AMBER if det[(o, key, m)] == "0/20" and m == "rules" else INK)
                             for m in ("rules", "iforest") for o in ("12:00", "00:00")])
    rows.append(["False alarms, " + str(FA_DAYS) + " normal days", str(FA_N), "", kn("false_alarms_iforest_test_label").split(" ")[0], ""])
    y = grid(s, MX, Inches(1.95), [Inches(4.3), Inches(1.95), Inches(1.95), Inches(1.95), Inches(1.68)], rows)
    text(s, MX, y + Inches(0.25), CW, Inches(1.4), [
        f"False alarms: 95 % upper bound {FA_UB:.2f} per 7 days for each method (0 in {FA_DAYS} days).",
        f"Sensitivity, 48 h window, leak: rules {sens[('12:00', 'rules')]} at 12:00 and {sens[('00:00', 'rules')]} at 00:00.",
        "20 seeded runs per fault and onset on the v2 twin. Source: results/table_detection.csv.",
    ], size=18, color=STEEL, space_after=6)
    notes(s, f"""
Backup for Q&A. Why rules and not machine learning? On the same runs, an Isolation Forest trained on normal days caught almost nothing within 36 hours; the rules caught three faults every time and the leak 19 of 20 at noon, 0 of 20 at midnight. Both had zero false alarms in {FA_DAYS} days, upper bound {FA_UB:.2f} per week.
""")

    # A2 forecast error
    s = appendix("A2", "The forecast errs by minutes, on the optimistic side")
    rows = [["Ice", "Mean bias", "MAE", "Worst", "Band"]]
    for k, lab in (("no_pcm", "None"), ("pcm_3kg", "3 kg"), ("pcm_6kg", "6 kg")):
        rows.append([lab, f"{f1(BIAS[k])} min", f"{f1(kn(f'forecast_mae_8C_{k}_min'))} min",
                     f"{f1(kn(f'forecast_worst_optimistic_8C_{k}_min'))} min",
                     (f"{COVER[k]}/16", AMBER if COVER[k] < 15 else INK)])
    y = grid(s, MX, Inches(2.0), [Inches(1.2), Inches(1.6), Inches(1.4), Inches(1.4), Inches(1.0)], rows)
    text(s, MX, y + Inches(0.25), Inches(6.6), Inches(1.8), [
        "Time for the food to reach 8 °C, 16 test cuts per ice load. Bias > 0 means optimistic.",
        "Band target 0.90: met without ice and with 3 kg, missed with 6 kg.",
    ], size=18, color=STEEL, space_after=6, line=1.05)
    fx = MX + Inches(7.0)
    fw = CW - Inches(7.0)
    fh = Emu(int(fw * 593 / 955))
    s.shapes.add_picture(str(ROOT / "results" / "fig6_safetime_vs_truth.png"), fx, Inches(2.0), fw, fh).name = \
        "Forecast against the twin's true safe time"
    notes(s, """
Backup for Q&A. Forecast error per ice load. The bias is positive, so we show the lower end of the band. With 6 kg the band held only 11 of 16, under the 0.90 target; refitting the margins on measured cuts is on the path.
""")

    # A3 impact assumptions
    s = appendix("A3", f"Impact assumptions: payback at least about {f0(PAYBACK_LO)} months")
    rows = [["Quantity", "Value", "Basis"],
            ["Twin room energy, normal", f"{kn('impact_twin_room_kWh_per_day_normal'):.2f} kWh/day", "v2 twin, Tunis August"],
            ["Twin room energy, fouled", f"{kn('impact_twin_room_kWh_per_day_fouled'):.2f} kWh/day", "v2 twin, Tunis August"],
            ["Energy saved (upper bound)", f"{f0(KWH)} kWh/year", "unnoticed 90 days (assumed)"],
            ["Tariff", "0.333-0.391 TND/kWh", "STEG low voltage"],
            ["Grid factor", "0.404-0.468 kg/kWh", "IFI 2019 / IEA 2023"],
            ["Device cost", f"{f0(BREAK_EVEN)} TND", "top of the brief's range"],
            ["Payback", f"{f1(PAYBACK_LO)}-{f1(PAYBACK_HI)} months", "energy only"]]
    grid(s, MX, Inches(1.95), [Inches(4.2), Inches(3.0), CW - Inches(7.2)], rows, row_h=Inches(0.55))
    text(s, MX, Inches(6.55), CW, Inches(0.5),
         "Unnoticed 30 days gives a longer payback; 180 days a shorter one. Source: results/table_impact.csv.",
         size=18, color=STEEL)
    notes(s, f"""
Backup for Q&A. The energy saving comes from catching a fouled condenser early. It is an August figure, so an upper bound, and it assumes fouling would go unnoticed 90 days a year. On energy alone the payback is at least about {f0(PAYBACK_LO)} months. The real case is one avoided stock loss worth {f0(BREAK_EVEN)} dinars.
""")

    # A4 BOM
    s = appendix("A4", "Bill of materials: off-the-shelf parts, circuit untouched")
    with open(ROOT / "docs" / "figures" / "bom.csv", encoding="utf-8") as fh:
        bom = list(csv.DictReader(fh))
    half = (len(bom) + 1) // 2
    colw_ = (CW - Inches(0.5)) / 2
    for c, part in enumerate((bom[:half], bom[half:])):
        x = MX + c * (colw_ + Inches(0.5))
        lines = [[(f"{r['qty']} × {r['part']}", {"bold": True}), (f"  {r['purpose'].split(' (')[0].split(';')[0]}", {"color": STEEL})]
                 for r in part]
        text(s, x, Inches(1.95), colw_, Inches(4.5), lines, size=18, space_after=7, line=1.0)
    text(s, MX, Inches(6.55), CW, Inches(0.5),
         "100-150 TND of parts (project brief). Full list with references: docs/figures/bom.csv.",
         size=18, color=STEEL)
    notes(s, """
Backup for Q&A. Every part is off the shelf. Nothing touches the refrigerant circuit: the probes clamp onto pipes, the current clamp goes around the compressor cable, the mains sense is a USB charger. A qualified electrician installs the relay.
""")

    prs.save(OUT)
    print(f"wrote {OUT} ({n} slides)")


if __name__ == "__main__":
    build()
