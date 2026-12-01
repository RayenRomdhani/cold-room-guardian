"""Build the Phase 2 technical report (docs/report/report.docx, optionally .pdf) from report.md.

Usage (from the repository root):

    python scripts/build_report.py            # refresh references in report.md, write report.docx
    python scripts/build_report.py --pdf      # also export report_word.pdf (needs Microsoft Word on Windows)

The submitted report.pdf is typeset from docs/report/report.tex (IEEE conference layout):

    cd docs/report && tectonic report.tex

report.tex and report.md carry the same text; edit both when the wording changes.

report.md is the master text for report.docx. It uses a small Markdown subset:

- ``# title`` (split at ": " into title and subtitle), ``## section``, ``### subsection``
- ``::: kicker | authors | subtitle`` (title block), ``::: abstract | contributions | note | refnote | table``
  ... ``:::`` blocks; a contributions block holds ``- item`` lines and an optional closing sentence
- ``- item`` bullets, ``**bold**``, ``*italic*``, ``code`` spans (rendered as plain text)
- ``![caption](path){width=12cm}`` figures; two images side by side:
  ``![caption](a.png; b.png){width=9cm; 7cm}`` (labelled (a) and (b) in the caption), or
  ``{height=5cm}`` to give every image the same height (widths follow the aspect ratios);
  ``new.png|old.jpg`` uses the first file that exists; ``a.png; b.png + c.png`` stacks b over c
  in the second column (labels (a), (b), (c))
- a ``::: table`` block: first line is the caption, then a pipe table

The references block between ``<!-- REFERENCES:START -->`` and ``<!-- REFERENCES:END -->`` is
regenerated from data/literature/ref_map.csv for every number cited in the text, with the IEEE
citation copied verbatim. Rows without a full citation are listed by short name and year with a
visible "[citation details to be completed by the team]" marker.
"""

from __future__ import annotations

import argparse
import csv
import re
import shutil
import subprocess
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor, Twips

ROOT = Path(__file__).resolve().parents[1]
MD = ROOT / "docs" / "report" / "report.md"
DOCX = ROOT / "docs" / "report" / "report.docx"
PDF = ROOT / "docs" / "report" / "report_word.pdf"
#: Line under the title of report.md for GitHub readers only; not copied into the docx.
PDF_LINK = "Formatted version with figures:"
REF_MAP = ROOT / "data" / "literature" / "ref_map.csv"
# references added after [63] for the report (standards, patents, products); same columns as ref_map
REF_EXTRA = ROOT / "docs" / "report" / "refs_extra.csv"

FONT = "Calibri"
BODY_PT = 10.0
MARGIN_LR = 1.9  # cm
SHORT_TITLE = "Cold-Room Guardian · Phase 2 technical report · TSYP14 IEEE IAS Technical Challenge"
# palette shared with the live view and the deck; signal red is kept for alarms and limits only
INK_HEX, COLD_HEX, ICE_HEX, SIGNAL_HEX = "13212E", "1F6F8B", "D6E6EE", "B42318"
ABSTRACT_FILL = "EEF4F7"  # a lighter tint of ice for long text
INK, COLD = RGBColor.from_string(INK_HEX), RGBColor.from_string(COLD_HEX)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
TODO_MARK = "[citation details to be completed by the team]"
REF_START, REF_END = "<!-- REFERENCES:START -->", "<!-- REFERENCES:END -->"


# --------------------------------------------------------------------------- references
def cited_numbers(text: str) -> list[int]:
    """Every reference number cited in the body (before the References heading)."""
    body = re.sub(r"<!--.*?-->", "", text.split("## References")[0], flags=re.S)
    nums: set[int] = set()
    for a, b in re.findall(r"\[(\d+)\]-\[(\d+)\]", body):
        nums.update(range(int(a), int(b) + 1))
    nums.update(int(n) for n in re.findall(r"\[(\d+)\]", body))
    return sorted(nums)


def reference_lines(nums: list[int]) -> list[str]:
    rows = {}
    for src in (REF_MAP, REF_EXTRA):
        if not src.exists():
            continue
        with src.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                n = int(row["final_ref"].strip("[]"))
                if n in rows:
                    raise SystemExit(f"[{n}] is defined twice ({src.name})")
                rows[n] = row
    out = []
    for n in nums:
        if n not in rows:
            raise SystemExit(f"[{n}] is cited but not in {REF_MAP}")
        row = rows[n]
        full = (row.get("full_citation_ieee") or "").strip()
        if full:
            # internal reading notes ("not opened", "not accessed") stay in ref_map, not in the report
            full = re.sub(r"\s*\((?:not opened|not accessed)[^()]*\)", "", full)
            out.append(f"[{n}] {full}")
        else:
            year = (row.get("year") or "").strip()
            year = year[:-2] if year.endswith(".0") else year
            name = row["source_short"].strip()
            if year and year not in name:
                name = f"{name}, {year}"
            link = (row.get("link") or "").strip()
            link_txt = f" [Online]. Available: {link}." if link else ""
            out.append(f"[{n}] {name}.{link_txt} {TODO_MARK}")
    return out


def refresh_references(text: str) -> str:
    lines = reference_lines(cited_numbers(text))
    block = REF_START + "\n" + "\n".join(lines) + "\n" + REF_END
    return re.sub(re.escape(REF_START) + r".*?" + re.escape(REF_END), lambda _: block, text, flags=re.S)


# --------------------------------------------------------------------------- docx helpers
INLINE = re.compile(r"(\*\*.+?\*\*|`[^`]+`|(?<![\w*])\*(?!\s)[^*]+?\*(?![\w*]))")


def add_inline(par, text: str, size: float | None = None, italic: bool = False, bold: bool = False,
               color: RGBColor | None = None):
    for part in INLINE.split(text):
        if not part:
            continue
        b, i = bold, italic
        if part.startswith("**") and part.endswith("**"):
            part, b = part[2:-2], True
        elif part.startswith("`") and part.endswith("`"):
            part = part[1:-1]
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            part, i = part[1:-1], not italic
        run = par.add_run(part)
        run.bold, run.italic = b, i
        if size:
            run.font.size = Pt(size)
        if color is not None:
            run.font.color.rgb = color


def styled_run(par, text: str, size: float, bold=False, italic=False, color: RGBColor = INK):
    run = par.add_run(text)
    run.bold, run.italic = bold, italic
    run.font.size = Pt(size)
    run.font.color.rgb = color
    return run


def set_spacing(par, before=0, after=4, line=1.08, keep_next=False):
    pf = par.paragraph_format
    pf.space_before, pf.space_after, pf.line_spacing = Pt(before), Pt(after), line
    pf.keep_with_next = keep_next
    pf.widow_control = True


PPR_ORDER = ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr",
             "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap",
             "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd",
             "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc",
             "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
             "sectPr", "pPrChange"]


def ppr_insert(p_pr, el):
    """Insert a child of w:pPr at its schema position (Word rejects out-of-order children)."""
    name = el.tag.split("}")[1]
    later = {qn(f"w:{t}") for t in PPR_ORDER[PPR_ORDER.index(name) + 1:]}
    for k, child in enumerate(p_pr):
        if child.tag in later:
            p_pr.insert(k, el)
            return el
    p_pr.append(el)
    return el


def border(p_pr, edge: str, color: str, size_eighths: int, space: int = 1):
    """Add one paragraph border edge (top/left/bottom/right) to a w:pPr element."""
    bdr = p_pr.find(qn("w:pBdr"))
    if bdr is None:
        bdr = ppr_insert(p_pr, OxmlElement("w:pBdr"))
    el = OxmlElement(f"w:{edge}")
    el.set(qn("w:val"), "single")
    el.set(qn("w:sz"), str(size_eighths))
    el.set(qn("w:space"), str(space))
    el.set(qn("w:color"), color)
    order = ["top", "left", "bottom", "right"]
    after = [c for c in bdr if c.tag.split("}")[1] in order[order.index(edge) + 1:]]
    if after:
        after[0].addprevious(el)
    else:
        bdr.append(el)


def shade_par(p_pr, fill: str):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    ppr_insert(p_pr, shd)


def shade(cell_or_par_element, fill: str):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    cell_or_par_element.append(shd)


def style_fonts(st, size: float, bold: bool, color: RGBColor):
    st.font.name, st.font.size, st.font.bold = FONT, Pt(size), bold
    st.font.color.rgb = color
    rpr = st.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rfonts.set(qn(attr), FONT)
    for theme_attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        if rfonts.get(qn(theme_attr)) is not None:
            del rfonts.attrib[qn(theme_attr)]


def add_field(par, code: str, size: float, color: RGBColor):
    """Insert a real Word field (PAGE, NUMPAGES) so Word fills in the number."""
    run = par.add_run()
    run.font.size, run.font.color.rgb = Pt(size), color
    for tag, text in (("begin", None), (None, code), ("separate", None), (None, "1"), ("end", None)):
        if tag:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), tag)
        elif text == code:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = f" {code} "
        else:
            el = OxmlElement("w:t")
            el.text = text
        run._r.append(el)


def setup_document() -> Document:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(MARGIN_LR)
    sec.top_margin, sec.bottom_margin = Cm(1.6), Cm(1.45)
    sec.header_distance = sec.footer_distance = Cm(0.7)
    sec.different_first_page_header_footer = True

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(BODY_PT)
    normal.font.color.rgb = INK
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    normal.paragraph_format.widow_control = True
    style_fonts(styles["Title"], 22, True, INK)
    style_fonts(styles["Heading 1"], 12.5, True, INK)
    style_fonts(styles["Heading 2"], 10.5, True, COLD)
    for name in ("Heading 1", "Heading 2"):
        styles[name].font.italic = False
    title_ppr = styles["Title"].element.pPr
    if title_ppr is not None and title_ppr.find(qn("w:pBdr")) is not None:
        title_ppr.remove(title_ppr.find(qn("w:pBdr")))
    styles["List Bullet"].font.name = FONT

    text_width = Cm(21.0 - 2 * MARGIN_LR)
    grey = RGBColor(0x5B, 0x67, 0x70)

    # running header (pages 2+): short title, right-aligned, thin ice rule below
    hpar = sec.header.paragraphs[0]
    hpar.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    styled_run(hpar, SHORT_TITLE, 8, color=grey)
    border(hpar._p.get_or_add_pPr(), "bottom", ICE_HEX, 6, 3)

    # footer on every page: team on the left, "page X of Y" on the right (real fields)
    for footer in (sec.footer, sec.first_page_footer):
        fpar = footer.paragraphs[0]
        tabs = fpar.paragraph_format.tab_stops
        for pos in (Twips(4680), Twips(9360)):  # the Footer style's own centre and right tabs
            tabs.add_tab_stop(pos, WD_TAB_ALIGNMENT.CLEAR)
        tabs.add_tab_stop(text_width, WD_TAB_ALIGNMENT.RIGHT)
        border(fpar._p.get_or_add_pPr(), "top", ICE_HEX, 6, 4)
        styled_run(fpar, "Team 7ARA YAGHORT", 8, color=grey)
        styled_run(fpar, "\tpage ", 8, color=grey)
        add_field(fpar, "PAGE", 8, grey)
        styled_run(fpar, " of ", 8, color=grey)
        add_field(fpar, "NUMPAGES", 8, grey)
    doc.core_properties.author = doc.core_properties.last_modified_by = "Team 7ARA YAGHORT"
    doc.core_properties.title = "Cold-Room Guardian: Phase 2 technical report"
    return doc


TBLPR_ORDER = ["tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize",
               "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar",
               "tblLook", "tblCaption", "tblDescription"]


def tblpr_insert(tbl_pr, el):
    name = el.tag.split("}")[1]
    later = {qn(f"w:{t}") for t in TBLPR_ORDER[TBLPR_ORDER.index(name) + 1:]}
    for k, child in enumerate(tbl_pr):
        if child.tag in later:
            tbl_pr.insert(k, el)
            return el
    tbl_pr.append(el)
    return el


def remove_borders(table):
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "nil")
        borders.append(el)
    tblpr_insert(tbl_pr, borders)


def rule_borders(table):
    """Booktabs-style rules: ink top and bottom rules, hairline rules between rows, no verticals."""
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    spec = {"top": ("single", 8, INK_HEX), "bottom": ("single", 8, INK_HEX),
            "insideH": ("single", 2, "C3CFD7"), "left": ("nil", 0, "auto"),
            "right": ("nil", 0, "auto"), "insideV": ("nil", 0, "auto")}
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        val, sz, color = spec[edge]
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), val)
        if val != "nil":
            el.set(qn("w:sz"), str(sz))
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), color)
        borders.append(el)
    tblpr_insert(tbl_pr, borders)
    mar = OxmlElement("w:tblCellMar")
    for edge, w in (("top", 17), ("bottom", 17), ("left", 85), ("right", 85)):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:w"), str(w))
        el.set(qn("w:type"), "dxa")
        mar.append(el)
    tblpr_insert(tbl_pr, mar)


def row_flags(row, header: bool):
    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:cantSplit"))
    if header:
        tr_pr.append(OxmlElement("w:tblHeader"))


def caption(doc, label: str, text: str, keep_next=False, table=False):
    par = doc.add_paragraph()
    centred = not table and len(text) < 120
    par.alignment = WD_ALIGN_PARAGRAPH.CENTER if centred else (
        WD_ALIGN_PARAGRAPH.LEFT if table else WD_ALIGN_PARAGRAPH.JUSTIFY)
    styled_run(par, label + " ", 9, bold=True, color=COLD)
    add_inline(par, text, size=9)
    if table:
        set_spacing(par, before=6, after=3, line=1.0, keep_next=True)
    else:
        set_spacing(par, before=3, after=7, line=1.0, keep_next=keep_next)
    return par


def resolve(path: str) -> Path:
    """``a.png|b.jpg``: the first file that exists (lets a newer capture replace an older one)."""
    options = [p.strip() for p in path.split("|")]
    for opt in options:
        if (ROOT / opt).exists():
            return ROOT / opt
    raise SystemExit(f"figure not found: {path}")


def outline_picture(inline_shape, color: str = "AEBBC4"):
    """Thin outline around a screenshot so its light background does not melt into the page."""
    sp_pr = inline_shape._inline.graphic.graphicData.pic.spPr
    ln = OxmlElement("a:ln")
    ln.set("w", "6350")
    fill = OxmlElement("a:solidFill")
    clr = OxmlElement("a:srgbClr")
    clr.set("val", color)
    fill.append(clr)
    ln.append(fill)
    sp_pr.append(ln)


def put_picture(par, path: Path, width_cm: float):
    shape = par.add_run().add_picture(str(path), width=Cm(width_cm))
    if path.name.startswith(("ui_", "wokwi_", "fig_live_view")):
        outline_picture(shape)
    return shape


def add_figure(doc, number: int, cap: str, columns: list[list[Path]], widths: list[float] | None,
               height: float | None):
    """One image, images side by side (columns), or a column of stacked images (``a.png + b.png``)."""
    if height is not None:  # equal heights, widths from each image's aspect ratio
        from PIL import Image

        aspects = []
        for col in columns:
            with Image.open(col[0]) as im:
                aspects.append(im.width / im.height)
        gap = 0.5 * (len(columns) - 1)
        avail = 21.0 - 2 * MARGIN_LR - 0.4
        h = min(height, (avail - gap) / sum(aspects))
        widths = [h * a for a in aspects]
    elif len(columns) > 1 and all(len(c) == 1 for c in columns):
        # side by side with given widths: no image may stand taller than the first one, so a
        # replacement screenshot with another aspect ratio cannot grow the figure (or the page count)
        from PIL import Image

        def aspect(p):
            with Image.open(p) as im:
                return im.width / im.height

        h0 = widths[0] / aspect(columns[0][0])
        widths = [widths[0]] + [min(w, h0 * aspect(c[0])) for c, w in zip(columns[1:], widths[1:])]
    if len(columns) == 1 and len(columns[0]) == 1:
        par = doc.add_paragraph()
        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        set_spacing(par, before=6, after=0, keep_next=True)
        put_picture(par, columns[0][0], widths[0])
    else:
        table = doc.add_table(rows=1, cols=len(columns))
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        remove_borders(table)
        row_flags(table.rows[0], header=False)
        tags = iter("abcdefgh")
        for cell, col, w in zip(table.rows[0].cells, columns, widths):
            cell.width = Cm(w + 0.4)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            for k, path in enumerate(col):
                par = cell.paragraphs[0] if k == 0 else cell.add_paragraph()
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                set_spacing(par, before=6 if k == 0 else 4, after=0, keep_next=True)
                put_picture(par, path, w)
                lab = cell.add_paragraph()
                lab.alignment = WD_ALIGN_PARAGRAPH.CENTER
                styled_run(lab, f"({next(tags)})", 9, bold=True, color=COLD)
                set_spacing(lab, before=1, after=0, line=1.0, keep_next=True)
    caption(doc, f"Fig. {number}.", cap)


NUMERIC = re.compile(r"^(\*\*)?[\d+≤≥−~<>-]")


def add_table(doc, lines: list[str]):
    cap = lines[0]
    m = re.match(r"(Table \d+\.)\s*(.*)", cap)
    caption(doc, m.group(1), m.group(2), table=True)
    body = lines[1:]
    explicit = None
    if body and body[0].strip().startswith("widths:"):  # optional column widths in cm
        explicit = [float(w) for w in body[0].split(":", 1)[1].split(",")]
        body = body[1:]
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in body
            if ln.strip() and not re.match(r"^\|?\s*-{3}", ln.strip())]
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    rule_borders(table)
    ncol = len(rows[0])
    text_w = 21.0 - 2 * MARGIN_LR
    if explicit:
        assert len(explicit) == ncol, "widths: must give one width per column"
        scale = text_w / sum(explicit)
        widths = [Cm(w * scale) for w in explicit]
    elif ncol == 2:
        widths = [Cm(text_w / 2)] * 2
    else:  # wide first column (criterion), equal narrow columns for the scores
        first = 8.6
        widths = [Cm(first)] + [Cm((text_w - first) / (ncol - 1))] * (ncol - 1)
    # right-align a column when (nearly) all its body cells start with a number or a bound
    numeric = []
    for j in range(ncol):
        cells = [r[j] for r in rows[1:] if r[j]]
        numeric.append(bool(cells) and sum(bool(NUMERIC.match(c)) for c in cells) / len(cells) >= 0.7)
    for i, row in enumerate(rows):
        summary = i > 0 and row[0].startswith("**")
        row_flags(table.rows[i], header=(i == 0))
        for j, text in enumerate(row):
            cell = table.cell(i, j)
            cell.width = widths[j]
            if i == 0 or summary:  # shading before vAlign keeps the tcPr children in schema order
                shade(cell._tc.get_or_add_tcPr(), INK_HEX if i == 0 else ICE_HEX)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            par = cell.paragraphs[0]
            if numeric[j]:
                par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            if i == 0:
                add_inline(par, text, size=8.5, bold=True, color=WHITE)
            else:
                add_inline(par, text, size=8.5)
            set_spacing(par, after=0, line=1.0, keep_next=(i < len(rows) - 1 and len(rows) <= 12))
    spacer = doc.add_paragraph()  # 1 pt line: separates the table from the next block without a blank line
    set_spacing(spacer, after=5, line=Pt(1))


# --------------------------------------------------------------------------- title block
def title_block(doc, title: str, blocks: dict[str, str]):
    main, _, sub = title.partition(": ")
    kicker = doc.add_paragraph()
    styled_run(kicker, blocks.get("kicker", ""), 9, bold=True, color=COLD)
    set_spacing(kicker, after=4, line=1.0)
    par = doc.add_paragraph(style="Title")
    styled_run(par, main, 24, bold=True, color=INK)
    set_spacing(par, after=2, line=1.0)
    if sub:
        sp = doc.add_paragraph()
        styled_run(sp, sub, 13, color=COLD)
        set_spacing(sp, after=8, line=1.05)
    meta = doc.add_paragraph()
    add_inline(meta, blocks.get("authors", ""), size=9.5, bold=True)
    set_spacing(meta, after=1, line=1.0)
    meta2 = doc.add_paragraph()
    add_inline(meta2, blocks.get("subtitle", ""), size=9.5, color=RGBColor(0x5B, 0x67, 0x70))
    set_spacing(meta2, after=8, line=1.0)
    border(meta2._p.get_or_add_pPr(), "bottom", COLD_HEX, 8, 6)


def boxed(par, fill: str = ABSTRACT_FILL):
    p_pr = par._p.get_or_add_pPr()
    border(p_pr, "left", COLD_HEX, 18, 6)
    shade_par(p_pr, fill)
    par.paragraph_format.left_indent = Cm(0.25)
    par.paragraph_format.right_indent = Cm(0.1)


def contributions(doc, block: list[str]):
    head = doc.add_paragraph()
    styled_run(head, "Key contributions", 10, bold=True, color=INK)
    set_spacing(head, before=6, after=2, keep_next=True)
    items = [b.strip()[2:] for b in block if b.strip().startswith("- ")]
    rest = " ".join(b.strip() for b in block if b.strip() and not b.strip().startswith("- "))
    for k, item in enumerate(items, 1):
        par = doc.add_paragraph()
        pf = par.paragraph_format
        pf.left_indent, pf.first_line_indent = Cm(0.6), Cm(-0.6)
        pf.tab_stops.add_tab_stop(Cm(0.6))
        par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        styled_run(par, f"C{k}\t", 9.5, bold=True, color=COLD)
        add_inline(par, item, size=9.5)
        set_spacing(par, after=2, line=1.05, keep_next=k < len(items))
    if rest:
        par = doc.add_paragraph()
        par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        add_inline(par, rest, size=9, italic=True, color=RGBColor(0x5B, 0x67, 0x70))
        set_spacing(par, before=2, after=4, line=1.0)
        border(par._p.get_or_add_pPr(), "bottom", ICE_HEX, 6, 4)


# --------------------------------------------------------------------------- markdown -> docx
FIG = re.compile(r"^!\[(?P<cap>.*)\]\((?P<paths>[^)]*)\)\{(?P<key>width|height)=(?P<w>[^}]*)\}\s*$")


def build(text: str) -> Document:
    doc = setup_document()
    lines = text.splitlines()
    i, fig_no, in_refs = 0, 0, False
    para_buf: list[str] = []
    title, head_blocks, title_done, refs_cols = None, {}, False, False

    def flush():
        if para_buf:
            par = doc.add_paragraph()
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            add_inline(par, " ".join(para_buf))
            set_spacing(par, after=4, line=1.04)
            para_buf.clear()

    def emit_title():
        nonlocal title_done
        if title is not None and not title_done:
            title_block(doc, title, head_blocks)
            title_done = True

    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if s.startswith("<!--") or s.startswith(PDF_LINK):
            flush(); i += 1; continue
        if s.startswith(":::"):
            flush()
            kind = s[3:].strip()
            j = i + 1
            block = []
            while lines[j].strip() != ":::":
                block.append(lines[j]); j += 1
            i = j + 1
            content = " ".join(b.strip() for b in block)
            if kind in ("kicker", "subtitle", "authors"):
                head_blocks[kind] = content
                continue
            emit_title()
            if kind == "table":
                add_table(doc, block)
            elif kind == "abstract":
                par = doc.add_paragraph()
                par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                label = "**Abstract.**"
                if content.startswith(label):
                    styled_run(par, "Abstract. ", 9.5, bold=True, color=COLD)
                    content = content[len(label):].strip()
                add_inline(par, content, size=9.5)
                set_spacing(par, before=2, after=4, line=1.08)
                boxed(par)
            elif kind == "contributions":
                contributions(doc, block)
            elif kind == "note":  # footnote-style note (assumptions)
                par = doc.add_paragraph()
                par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                add_inline(par, content, size=8, color=RGBColor(0x3A, 0x46, 0x50))
                set_spacing(par, before=4, after=4, line=1.0)
                border(par._p.get_or_add_pPr(), "top", ICE_HEX, 6, 3)
            elif kind == "refnote":
                par = doc.add_paragraph()
                add_inline(par, content, size=8, italic=True, color=RGBColor(0x5B, 0x67, 0x70))
                set_spacing(par, after=3, keep_next=True)
            continue
        if s.startswith("# "):
            flush()
            title = s[2:].strip()
        elif s.startswith("## "):
            flush()
            emit_title()
            in_refs = s[3:].strip() == "References"
            h = doc.add_heading(s[3:], level=1)
            set_spacing(h, before=11, after=4, line=1.0, keep_next=True)
            border(h._p.get_or_add_pPr(), "bottom", ICE_HEX, 6, 2)
        elif s.startswith("### "):
            flush()
            h = doc.add_heading(s[4:], level=2)
            set_spacing(h, before=6, after=2, line=1.0, keep_next=True)
        elif FIG.match(s):
            flush()
            m = FIG.match(s)
            fig_no += 1
            columns = [[resolve(p) for p in col.split("+")] for col in m["paths"].split(";")]
            vals = [float(w.strip().removesuffix("cm")) for w in m["w"].split(";")]
            if m["key"] == "height":
                add_figure(doc, fig_no, m["cap"], columns, None, vals[0])
            else:
                add_figure(doc, fig_no, m["cap"], columns, vals, None)
        elif s.startswith("- "):
            flush()
            par = doc.add_paragraph(style="List Bullet")
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            add_inline(par, s[2:])
            set_spacing(par, after=1.5, line=1.04)
        elif in_refs and re.match(r"^\[\d+\] ", s):
            flush()
            if not refs_cols:  # references in two columns, as in a journal paper
                refs_cols = True
                sec = doc.add_section(WD_SECTION.CONTINUOUS)
                cols = sec._sectPr.find(qn("w:cols"))
                if cols is None:
                    cols = OxmlElement("w:cols")
                    sec._sectPr.append(cols)
                cols.set(qn("w:num"), "2")
                cols.set(qn("w:space"), "454")
            par = doc.add_paragraph()
            par.paragraph_format.left_indent = Cm(0.55)
            par.paragraph_format.first_line_indent = Cm(-0.55)
            add_inline(par, s, size=7)
            set_spacing(par, after=0, line=1.0)
        elif not s:
            flush()
        else:
            para_buf.append(s)
        i += 1
    flush()
    return doc


# --------------------------------------------------------------------------- pdf
def export_pdf(docx: Path, pdf: Path) -> int | None:
    """Export with docx2pdf if installed, else Word through PowerShell COM. Returns the page count."""
    try:
        from docx2pdf import convert  # type: ignore

        convert(str(docx), str(pdf))
        return None
    except ImportError:
        pass
    if not shutil.which("powershell"):
        print("No PDF converter found (docx2pdf or Microsoft Word). Export the PDF from Word.")
        return None
    ps = (
        "$w = New-Object -ComObject Word.Application; $w.Visible = $false; "
        f"$d = $w.Documents.Open('{docx}'); "
        f"$d.ExportAsFixedFormat('{pdf}', 17); "
        "$n = $d.ComputeStatistics(2); $d.Close($false); $w.Quit(); Write-Output $n"
    )
    res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stderr)
        return None
    return int(res.stdout.strip().splitlines()[-1])


def make_derived_figures() -> None:
    """Report-only crops of the results figures (the results figures themselves are not changed)."""
    from PIL import Image

    src = ROOT / "results" / "fig7_literature_validation.png"
    with Image.open(src) as im:
        # bottom panel of fig7 (room-scale checks), rows found from the blank bands
        top = round(im.height * 640 / 1277)
        bottom = round(im.height * 1166 / 1277)  # drop the source line; the caption cites the sources
        im.crop((0, top, im.width, bottom)).save(ROOT / "docs" / "report" / "fig5_room_checks.png", dpi=(150, 150))
    # top of the live view during a cut (app bar, red alarm band, status row); the 6 h chart is left out
    with Image.open(ROOT / "docs" / "figures" / "ui_power_cut.png") as im:
        cut = round(im.height * 660 / 1080)
        im.crop((0, 0, im.width, cut)).save(ROOT / "docs" / "report" / "fig_live_view_cut.png")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pdf", action="store_true", help="also export report_word.pdf (the submitted report.pdf is built from report.tex)")
    args = ap.parse_args()

    make_derived_figures()
    text = MD.read_text(encoding="utf-8")
    new = refresh_references(text)
    if new != text:
        MD.write_text(new, encoding="utf-8", newline="\n")
        print(f"references refreshed in {MD.relative_to(ROOT)}")
    doc = build(new)
    doc.save(DOCX)
    print(f"wrote {DOCX.relative_to(ROOT)}")
    if args.pdf:
        pages = export_pdf(DOCX, PDF)
        if PDF.exists():
            print(f"wrote {PDF.relative_to(ROOT)}" + (f" ({pages} pages)" if pages else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
