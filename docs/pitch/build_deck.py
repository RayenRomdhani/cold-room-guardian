"""Generator of the first pitch deck (Cold-Room Guardian, TSYP14 IEEE IAS challenge).

The submitted deck, docs/pitch/deck.pptx, is the team's redesigned version and is not built by
this script. This script writes docs/pitch/deck_generated.pptx so it can never overwrite it.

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
OUT = Path(__file__).resolve().parent / "deck_generated.pptx"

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


def rule(slide, x, y, w, color=None):
    """A hairline that carries structure (table rows, column tops)."""
    return rect(slide, x, y, w, Emu(12700), color or RGBColor(0xC8, 0xD0, 0xD8))


def foot(slide, t):
    """One supporting line at the bottom of the grid."""
    return text(slide, MX, Inches(6.6), CW, Inches(0.45), t, size=18, color=STEEL, name="Footnote")


def picture(slide, path, x, y, w=None, h=None, crop_bottom=0.0, name=None):
    pic = slide.shapes.add_picture(str(path), x, y, w, h)
    if crop_bottom:
        # keep the width, cut the bottom: the visible height shrinks by the same fraction
        full_h = pic.height
        pic.crop_bottom = crop_bottom
        pic.height = Emu(int(full_h * (1 - crop_bottom)))
    if name:
        pic.name = name
    return pic


# ---------------------------------------------------------------- slides
def build():
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    prs.core_properties.title = "Cold-Room Guardian"
    prs.core_properties.author = "Team 7ARA YAGHORT"
    prs.core_properties.last_modified_by = "Team 7ARA YAGHORT"
    prs.core_properties.subject = "TSYP14 IEEE IAS Technical Challenge, pitch"
    TOTAL = 13
    n = 0
    FIG = ROOT / "docs" / "figures"
    TOP = Inches(2.0)  # first content line under the title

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
    text(s, Inches(8.9), Inches(2.0), Inches(3.7), Inches(1.4), "05:29", size=96, bold=True,
         color=WHITE, align=PP_ALIGN.RIGHT)
    text(s, Inches(8.9), Inches(3.45), Inches(3.7), Inches(0.4), "food safe until", size=22,
         color=ICE, align=PP_ALIGN.RIGHT)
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
    cols = [("+30 %", "electricity demand at the afternoon peak"),
            ("> 50 M", "TND of direct losses, one estimate"),
            ("70 %", "of restaurants affected")]
    gap = Inches(0.5)
    cw = (CW - 2 * gap) / 3
    for i, (big, small) in enumerate(cols):
        x = MX + i * (cw + gap)
        rule(s, x, Inches(2.25), cw, COLD)
        text(s, x, Inches(2.45), cw, Inches(1.1), big, size=56, bold=True, color=COLD)
        text(s, x, Inches(3.6), cw, Inches(0.9), small, size=22, line=1.05)
    text(s, MX, Inches(4.95), CW, Inches(1.0),
         [[("The law asks for automatic recorders. ", {}),
           ("In practice: a thermometer and a paper log.", {"bold": True})]],
         size=26, color=INK, line=1.1)
    foot(s, "La Presse, 16-17 Jul 2026 · Mosaïque FM, 27 Jul 2026 · JORT 2013, arrêté of 4 Jan 2013, Art. 24")
    notes(s, """
[0:15-0:45]
Summer 2026. STEG ran unannounced cuts across the country, with demand about thirty percent above normal in the afternoon peak.
One economist put the direct losses above fifty million dinars, and seventy percent of restaurants were hit.
Dairies, pastry shops and fish processors keep their stock in walk-in cold rooms.
And the law already asks meat establishments for automatic temperature recorders, with records kept for a year. In practice, we see a thermometer and a paper log.
(No published figure exists for food lost in cold rooms, so we claim none.)
""")

    # 3 ---------------------------------------------------------------- AS-IS
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "Today the room is watched by hand, with four blind spots")
    steps = [("Operation", "B1", "Paper log, no compressor data"),
             ("Maintenance", "B2", "Fouling and leaks hide until the breakdown"),
             ("Power cut", "B3", "Safe time unknown: staff open the door"),
             ("Power back", "B4", "All compressors restart at once")]
    gap = Inches(0.45)
    cw = (CW - 3 * gap) / 4
    for i, (stage, b, bott) in enumerate(steps):
        x = MX + i * (cw + gap)
        text(s, x, Inches(2.3), cw, Inches(0.4), stage, size=20, color=STEEL)
        rule(s, x, Inches(2.8), cw, COLD if b == "B3" else None)
        text(s, x, Inches(3.0), cw, Inches(0.9), b, size=48, bold=True,
             color=SIGNAL if b == "B3" else COLD)
        text(s, x, Inches(4.0), cw, Inches(1.4), bott, size=22, line=1.05)
    foot(s, "Constraints: circuit untouched (EN 378) · about 150 TND · food limit 8 °C · cuts unannounced")
    notes(s, """
[0:45-1:15]
Here is the process today.
Someone reads a thermometer two or three times a day and writes it on paper. Nobody watches the compressor, so a dirty condenser or a leak stays hidden until the breakdown.
During a cut nobody knows the safe time, so staff open the door to check, which warms the room, or they throw the stock away.
And when the power returns, every compressor starts at once, just when the grid is weakest.
Four bottlenecks, B1 to B4. B3 is the one we attack first.
""")

    # 4 ---------------------------------------------------------------- state of the art
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "No product forecasts the food's safe time today")
    lw = Inches(5.4)
    rows = [("Cloud loggers", "Air temperature and a threshold alarm"),
            ("Controller supervision", "Only on the maker's own controllers"),
            ("Patents", "One function each")]
    y = Inches(2.2)
    for head, body in rows:
        rule(s, MX, y, lw)
        text(s, MX, y + Inches(0.15), lw, Inches(0.45), head, size=22, bold=True)
        text(s, MX, y + Inches(0.62), lw, Inches(0.45), body, size=20, color=STEEL)
        y += Inches(1.3)
    gx = MX + lw + Inches(0.9)
    gw = CW - lw - Inches(0.9)
    text(s, gx, Inches(2.2), gw, Inches(0.4), "The gap", size=20, color=COLD)
    text(s, gx, Inches(2.7), gw, Inches(2.6),
         "A food safe-time forecast, on a room that already exists, with a tested bound.",
         size=34, bold=True, color=INK, line=1.05)
    foot(s, "Closest prior art: US 8,033,134 B2, a new battery-backed fridge; no accuracy reported")
    notes(s, """
[1:15-1:40]
Cloud loggers such as Testo Saveris or Monnit record the air and raise a threshold alarm. Controller makers' supervision, Danfoss or Copeland, needs their own controllers. Patents each cover one function: a restart delay, a leak alarm, ice packs in a cabinet.
The closest, a Whirlpool patent, is a new battery-backed fridge that displays the time before its compartment turns critical, with no accuracy reported.
No product forecasts the food's safe time on a room that already exists, with a tested bound. That is our gap.
(If asked: patent US 9,651,286 from Copeland, current-based charge estimation, is active to 2030; it needs a liquid-line probe on the circuit. Standards: EN 12830, Codex HACCP, ISO 22000, EN 378.)
""")

    # 5 ---------------------------------------------------------------- alternatives
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "The clamp-on retrofit wins: 4.30 against 3.15 and 2.55")
    alts = [("A", "Cloud logger", "3.15", "Blind to the compressor, silent in a cut"),
            ("B", "New controller or BMS", "2.55", "Needs a technician, no public price"),
            ("C", "ESP32 retrofit (ours)", "4.30", "Faults, food forecast, alerts, HACCP log")]
    gap = Inches(0.4)
    cw = (CW - 2 * gap) / 3
    for i, (k, name, score, line_) in enumerate(alts):
        x = MX + i * (cw + gap)
        ours = k == "C"
        c1 = WHITE if ours else INK
        c2 = ICE if ours else STEEL
        if ours:
            rect(s, x, Inches(2.1), cw, Inches(3.9), COLD, rounded=True, name="Alternative C")
        else:
            rule(s, x, Inches(2.1), cw)
        pad = Inches(0.3) if ours else 0
        text(s, x + pad, Inches(2.35), cw - 2 * pad, Inches(0.5),
             [[(f"{k}  ", {"color": c2}), (name, {"bold": True})]], size=22, color=c1)
        text(s, x + pad, Inches(3.0), cw - 2 * pad, Inches(1.3), score, size=72, bold=True, color=c1)
        text(s, x + pad, Inches(4.5), cw - 2 * pad, Inches(1.2), line_, size=20, color=c1, line=1.05)
    foot(s, "Weighted score out of 5: cost, food safety, retrofit, fault detection, energy, maintainability")
    notes(s, """
[1:40-2:05]
Three options. A cloud logger is cheap and certifiable, but blind to the compressor and silent during a cut: its router loses power too.
Replacing the controller does everything, but needs a technician and has no public price.
Our clamp-on retrofit scores 4.30, against 3.15 and 2.55. Its weakness: not certified yet, and ice covers hours, not days. Inside it, ice packs beat a UPS, which costs five to over twenty times more per kilowatt-hour stored.
(If asked: weights cost 0.25, food safety 0.25, retrofit 0.15, fault detection 0.15, energy and grid 0.10, maintainability 0.10, team judgement. Moving any single weight by 0.05 shifts the gap by at most 0.25; only making EN 12830 certification a pass-or-fail gate flips the ranking.)
""")

    # 6 ---------------------------------------------------------------- solution
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "One box beside the room: sense, analyse, alert")
    lw = Inches(6.6)
    steps = [("Sense", "4 probes, door, mains, current clamp"),
             ("Analyse", "Fault rules and the food safe-time forecast"),
             ("Alert", "Web view, Telegram, staggered restart")]
    y = Inches(2.25)
    for i, (h, b) in enumerate(steps, 1):
        rule(s, MX, y, lw)
        text(s, MX, y + Inches(0.2), Inches(0.7), Inches(0.8), str(i), size=40, bold=True, color=COLD)
        text(s, MX + Inches(0.8), y + Inches(0.2), lw - Inches(0.8), Inches(0.5), h, size=24, bold=True)
        text(s, MX + Inches(0.8), y + Inches(0.7), lw - Inches(0.8), Inches(0.5), b, size=20, color=STEEL)
        y += Inches(1.35)
    foot(s, "100-150 TND of parts · refrigerant circuit never touched")
    ph_h = Inches(4.6)
    ph_w = Emu(int(ph_h * 780 / 1060))
    pic = s.shapes.add_picture(str(FIG / "ui_phone.png"), W - MX - ph_w, Inches(2.0), ph_w, ph_h)
    pic.crop_top = 190 / 1688
    pic.crop_bottom = 1 - 1250 / 1688
    pic.name = "Owner's phone view during a power cut"
    notes(s, """
[2:05-2:25]
So this is the box. It senses: four temperature probes, a door contact, a mains sense and a current clamp on the compressor cable.
It analyses: fault rules on the compressor cycles, the food safe-time forecast, and a daily HACCP log.
And it alerts: this is what the owner sees on the phone during a cut. Plus Telegram, and a relay that staggers the restart when the power comes back.
100 to 150 dinars of parts, and the refrigerant circuit is never touched.
""")

    # 7 ---------------------------------------------------------------- evidence
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "Designed to the pin, and the firmware runs in Wokwi")
    ih = Inches(4.5)
    sw = Emu(int(ih * 2671 / 2117))
    ww = Emu(int(ih * 990 / 1134))
    gap = Emu(int(CW - sw - ww))
    rect(s, MX, Inches(1.95), sw, ih, WHITE, name="Schematic background")
    picture(s, FIG / "schematic.png", MX, Inches(1.95), sw, ih, name="ESP32 front-end schematic")
    picture(s, FIG / "wokwi_sim.png", MX + sw + gap, Inches(1.95), ww, ih,
            name="Wokwi simulation with serial monitor")
    foot(s, "Schematic (left), same firmware in Wokwi (right). Proof of concept in simulation.")
    notes(s, """
[2:25-2:40]
And this is not a drawing. On the left, the front-end schematic, down to the pins. On the right, the same firmware compiled and running on a simulated ESP32 in Wokwi: it finds the four probes, connects over MQTT, and logs a power-cut row when the mains input drops.
Our proof of concept is simulation only, from the sensors to the alerts, with the room as a digital twin. Here is what it does during a power cut.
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
    s.shapes.add_picture(str(FIG / "ui_power_cut.png"), vx, vy, vw, vh).name = \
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
After the video (5 s): "So the owner gets one time, food safe until 05:29, on the screen and on the phone, without opening the door. That time is the lower end of a range, and the range is what we validated."
If the video fails: stay on this slide, narrate the poster frame in 30 s, move on.
Production: Insert > Video > This Device, size it to the frame, Playback > Start: When Clicked On; then delete the placeholder and its label.
""")

    # 9 ---------------------------------------------------------------- detection
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, f"3 faults caught every time; 0 false alarms in {FA_DAYS} days")
    tx = MX
    TW = Inches(7.4)
    colx = [tx, tx + Inches(3.3), tx + Inches(5.35)]
    colw = [Inches(3.2), Inches(2.0), Inches(2.05)]
    ty = Inches(2.2)
    for x, w_, h_ in zip(colx, colw, ["20 runs each", "Starts at noon", "Starts at midnight"]):
        text(s, x, ty, w_, Inches(0.4), h_, size=18, color=STEEL,
             align=PP_ALIGN.LEFT if x == tx else PP_ALIGN.RIGHT)
    ty += Inches(0.55)
    for lab, a, b, _d in DET:
        rule(s, tx, ty - Inches(0.1), TW)
        miss = b == "0/20"
        for j, (x, w_, v) in enumerate(zip(colx, colw, [lab, a, b])):
            text(s, x, ty, w_, Inches(0.5), v, size=24, bold=j > 0,
                 color=AMBER if (miss and j == 2) else INK,
                 align=PP_ALIGN.LEFT if j == 0 else PP_ALIGN.RIGHT)
        ty += Inches(0.75)
    text(s, tx, ty + Inches(0.1), TW, Inches(0.8),
         "Night-time leak: hidden for 36 h by summer variability",
         size=20, color=AMBER)
    fx = MX + TW + Inches(0.9)
    fw = CW - TW - Inches(0.9)
    text(s, fx, Inches(2.2), fw, Inches(0.4), "False alarms", size=18, color=STEEL)
    text(s, fx, Inches(2.6), fw, Inches(1.6), str(FA_N), size=120, bold=True, color=COLD)
    text(s, fx, Inches(4.35), fw, Inches(1.2),
         [f"in {FA_DAYS} fresh normal days", [(f"≤ {FA_UB:.2f} per 7 days (95 %)", {"bold": True})]],
         size=22, space_after=4, line=1.05)
    foot(s, "Digital twin of a small walk-in room, Tunis August climate; 36 h detection window")
    notes(s, f"""
[4:20-4:50]
Does it work? We tested it on a digital twin of a small walk-in room in a Tunis August climate.
In 160 seeded fault runs, a fouled condenser, an open door and a power cut were caught every time.
A refrigerant leak was caught in 19 of 20 runs starting at noon, but in none of 20 starting at midnight: at night it hides in the normal summer variability. With a 48 hour window the rules find 20 of 20.
And in {FA_DAYS} fresh normal days: zero false alarms, upper bound {FA_UB:.2f} per week.
(Median delays: fouled condenser {DET[0][3]}, door {DET[1][3]}, power cut {DET[2][3]}, leak {DET[3][3]}.)
""")

    # 10 --------------------------------------------------------------- safe time
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, f"6 kg of ice adds {f0(GAIN['pcm_6kg'])} minutes of safe food")
    text(s, MX, Inches(1.95), Inches(6.6), Inches(0.4),
         "Minutes until the food reaches 8 °C, mean of 16 cuts", size=18, color=STEEL)
    cd = CategoryChartData()
    cd.categories = ["No ice", "3 kg ice", "6 kg ice"]
    cd.add_series("Food time to 8 °C (min)", [round(SAFE[k]) for k in ("no_pcm", "pcm_3kg", "pcm_6kg")])
    gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, MX, Inches(2.35), Inches(6.6),
                            Inches(4.15), cd)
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
    for i, col in enumerate((MIST, COLD, FOOD)):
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
    rx = MX + Inches(7.4)
    rw = CW - Inches(7.4)
    text(s, rx, Inches(2.2), rw, Inches(0.4), "The forecast", size=18, color=STEEL)
    text(s, rx, Inches(2.6), rw, Inches(1.2), f"{f1(BIAS['no_pcm'])}-{f1(BIAS['pcm_6kg'])} min",
         size=54, bold=True, color=COLD)
    text(s, rx, Inches(3.65), rw, Inches(0.5), "optimistic on average, so we show the band's lower end",
         size=20, line=1.05)
    rule(s, rx, Inches(4.75), rw)
    text(s, rx, Inches(4.9), rw, Inches(1.2),
         [[("Band held 15/16 ", {"bold": True}), ("without ice and with 3 kg; ", {}),
           (f"{COVER['pcm_6kg']}/16 with 6 kg", {"bold": True, "color": AMBER})]],
         size=20, line=1.05)
    notes(s, f"""
[4:50-5:15]
Without ice, the food reaches 8 degrees {f0(SAFE['no_pcm'])} minutes after a cut. Three kilograms of ice add {f0(GAIN['pcm_3kg'])} minutes; six add {f0(GAIN['pcm_6kg'])}.
Our forecast is slightly optimistic, by {f1(BIAS['no_pcm'])} to {f1(BIAS['pcm_6kg'])} minutes on average, so the owner sees the lower end of a band.
That band held in 15 of 16 cuts without ice and with 3 kilograms, but only {COVER['pcm_6kg']} of 16 with 6, below our 90 percent target.
(If asked: the model form fits {N_CURVES} published warming curves, RMSE {RMSE_LO:.2f} to {RMSE_HI:.2f} degrees without ice; worst optimistic miss with 6 kg is {f1(WORST6)} min.)
""")

    # 11 --------------------------------------------------------------- impact
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "One room: safer food, a lower grid peak, less energy")
    cols = [("Technical", f"−{f0(PEAK_RED)} %", f"restart peak of 4 rooms, {f0(PEAK_SIM)} A → {f0(PEAK_STAG)} A"),
            ("Economic", f"{f0(BREAK_EVEN)} TND", "one avoided stock loss pays for the box"),
            ("Environmental", f"≤ {f0(CO2_HI)} kg", "CO₂ a year, fouled condenser caught early")]
    gap = Inches(0.5)
    cw = (CW - 2 * gap) / 3
    for i, (lab, big, sub) in enumerate(cols):
        x = MX + i * (cw + gap)
        text(s, x, Inches(2.2), cw, Inches(0.4), lab, size=20, color=STEEL)
        rule(s, x, Inches(2.7), cw, COLD)
        text(s, x, Inches(2.9), cw, Inches(1.3), big, size=60, bold=True, color=COLD)
        text(s, x, Inches(4.25), cw, Inches(1.0), sub, size=22, line=1.05)
    foot(s, f"Energy alone: ≤ {f0(KWH)} kWh and ≤ {f0(TND_HI)} TND a year, payback at least about "
            f"{f0(PAYBACK_LO)} months; upper bounds")
    notes(s, f"""
[5:15-5:45]
Impact for one room. Technical: up to {f0(GAIN['pcm_6kg'])} extra minutes of safe food with ice, and the staggered restart cuts the peak of four rooms from {f0(PEAK_SIM)} to {f0(PEAK_STAG)} amps, {f0(PEAK_RED)} percent less.
Economic: one avoided loss of stock worth {f0(BREAK_EVEN)} dinars pays for the box. On energy alone, {f0(TND_LO)} to {f0(TND_HI)} dinars a year, the payback is at least about {f0(PAYBACK_LO)} months, because our saving is an upper bound.
Environmental: catching a fouled condenser early saves up to {f0(KWH)} kilowatt-hours and {f0(CO2_LO)} to {f0(CO2_HI)} kilograms of CO2 a year, again an upper bound.
(Assumptions: twin room, STEG low-voltage tariff 0.333-0.391 TND/kWh, grid 0.404-0.468 kg CO2/kWh, device 150 TND; appendix A3.)
""")

    # 12 --------------------------------------------------------------- what is new
    n += 1
    s = new_slide(prs)
    chrome(s, n, TOTAL)
    title(s, "Four differences from the closest patent")
    diffs = [("Clamps onto an existing room", "the patent is a new appliance"),
             ("Forecasts food, not air", "the air hits 8 °C long before the food"),
             ("Learns from its own cycles", "no expert set-up on site"),
             ("Shows a tested lower bound", f"15/16 cuts, {COVER['pcm_6kg']}/16 with 6\u00a0kg of ice")]
    gap = Inches(0.6)
    cw = (CW - gap) / 2
    for i, (h, b) in enumerate(diffs):
        x = MX + (i % 2) * (cw + gap)
        y = Inches(2.2) + (i // 2) * Inches(2.05)
        rule(s, x, y, cw)
        text(s, x, y + Inches(0.2), Inches(0.8), Inches(1.0), str(i + 1), size=48, bold=True, color=COLD)
        text(s, x + Inches(0.9), y + Inches(0.3), cw - Inches(0.9), Inches(0.5), h, size=24, bold=True)
        text(s, x + Inches(0.9), y + Inches(0.85), cw - Inches(0.9), Inches(0.5), b, size=20, color=STEEL)
    foot(s, "Versus US 8,033,134 B2: battery-backed fridge showing a time to critical, no accuracy reported")
    notes(s, f"""
[5:45-6:05]
What is new? Against the closest patent, four things.
One, we clamp onto a room that already exists; the patent is a new fridge.
Two, we forecast the food, not the air.
Three, we learn the room from its own compressor cycles, so nobody has to configure a thermal model.
Four, we show a tested lower bound, and we say where it holds: 15 of 16 cuts without ice, {COVER['pcm_6kg']} of 16 with six kilograms.
""")

    # 13 --------------------------------------------------------------- close (stays up during Q&A)
    n += 1
    s = new_slide(prs, INK)
    text(s, MX, Inches(1.6), Inches(11.5), Inches(2.0),
         "Know how long the food is safe, without opening the door.", size=48, bold=True,
         color=WHITE, line=1.05, name="Title")
    text(s, MX, Inches(3.75), CW, Inches(0.5),
         "Retrofit ESP32 · food safe-time forecast · fault rules · HACCP log · alerts",
         size=22, color=ICE)
    text(s, MX, Inches(4.75), CW, Inches(0.9),
         [[("Next: ", {"bold": True, "color": WHITE}),
           ("calibrate on a real room, catch the night-time leak, refit the 6 kg band, "
            "pilot in one SME room, then EN 12830.", {})]],
         size=20, color=MIST, line=1.1)
    text(s, MX, Inches(6.55), Inches(6), Inches(0.4), "Team 7ARA YAGHORT", size=20, bold=True, color=WHITE)
    text(s, W - MX - Inches(5), Inches(6.55), Inches(5), Inches(0.4), "Questions welcome",
         size=20, color=ICE, align=PP_ALIGN.RIGHT)
    notes(s, """
[6:05-6:25]
What is not proven yet: the twin is not calibrated on a real room, the night-time leak, and the 6 kilogram band. The path: a bench box with seeded faults and a food-simulant probe, margins refitted on measured cuts, a pilot in one SME cold room, then EN 12830 certification.
Cold-Room Guardian: know how long the food is safe, without opening the door. Thank you; we are happy to take your questions.
(Leave this slide up during Q&A. Appendix: type 14 to 17 and Enter.)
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
