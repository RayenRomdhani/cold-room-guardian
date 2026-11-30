"""Build the Phase 2 technical report (docs/report/report.docx, optionally .pdf) from report.md.

Usage (from the repository root):

    python scripts/build_report.py            # refresh references in report.md, write report.docx
    python scripts/build_report.py --pdf      # also export report.pdf (needs Microsoft Word on Windows)

report.md is the master text. It uses a small Markdown subset:

- ``# title``, ``## section``, ``### subsection``
- ``::: subtitle | authors | abstract | refnote | table`` ... ``:::`` blocks
- ``- item`` bullets, ``**bold**``, ``*italic*``, ``code`` spans (rendered as plain text)
- ``![caption](path){width=12cm}`` figures; two images side by side:
  ``![caption](a.png; b.png){width=9cm; 7cm}`` (labelled (a) and (b) in the caption)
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
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
MD = ROOT / "docs" / "report" / "report.md"
DOCX = ROOT / "docs" / "report" / "report.docx"
PDF = ROOT / "docs" / "report" / "report.pdf"
#: Line under the title of report.md for GitHub readers only; not copied into the docx.
PDF_LINK = "Formatted version with figures:"
REF_MAP = ROOT / "data" / "literature" / "ref_map.csv"
# references added after [63] for the report (standards, patents, products); same columns as ref_map
REF_EXTRA = ROOT / "docs" / "report" / "refs_extra.csv"

FONT = "Calibri"
BODY_PT = 10.0
ACCENT = RGBColor(0x1F, 0x3A, 0x5F)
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


def add_inline(par, text: str, size: float | None = None, italic: bool = False, bold: bool = False):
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


def set_spacing(par, before=0, after=4, line=1.08, keep_next=False):
    pf = par.paragraph_format
    pf.space_before, pf.space_after, pf.line_spacing = Pt(before), Pt(after), line
    pf.keep_with_next = keep_next


def setup_document() -> Document:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.0)
    sec.top_margin, sec.bottom_margin = Cm(1.8), Cm(1.8)

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(BODY_PT)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    for name, size in (("Title", 16), ("Heading 1", 12.5), ("Heading 2", 11)):
        st = styles[name]
        st.font.name, st.font.size, st.font.bold = FONT, Pt(size), True
        st.font.color.rgb = ACCENT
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
    styles["Title"].element.pPr.find(qn("w:pBdr")) is not None and styles["Title"].element.pPr.remove(
        styles["Title"].element.pPr.find(qn("w:pBdr")))
    styles["List Bullet"].font.name = FONT

    # footer with page number
    fpar = sec.footer.paragraphs[0]
    fpar.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = fpar.add_run("Cold-Room Guardian · Team 7ARA YAGHORT · TSYP14 IEEE IAS Challenge, Phase 2 · page ")
    r.font.size = Pt(8)
    r.font.color.rgb = RGBColor(0x60, 0x60, 0x60)
    add_page_field(fpar)
    doc.core_properties.author = doc.core_properties.last_modified_by = "Team 7ARA YAGHORT"
    return doc


def add_page_field(par):
    run = par.add_run()
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x60, 0x60, 0x60)
    for tag, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if tag:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), tag)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = text
        run._r.append(el)


def shade(cell_or_par_element, fill: str):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    cell_or_par_element.append(shd)


def remove_borders(table):
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "nil")
        borders.append(el)
    tbl_pr.append(borders)


def caption(doc, label: str, text: str, keep_next=False):
    par = doc.add_paragraph()
    par.alignment = WD_ALIGN_PARAGRAPH.CENTER if len(text) < 110 else WD_ALIGN_PARAGRAPH.JUSTIFY
    run = par.add_run(label + " ")
    run.bold, run.font.size = True, Pt(9)
    add_inline(par, text, size=9)
    set_spacing(par, before=2, after=8, keep_next=keep_next)
    return par


def add_figure(doc, number: int, cap: str, paths: list[str], widths: list[float]):
    if len(paths) == 1:
        par = doc.add_paragraph()
        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        set_spacing(par, before=4, after=0, keep_next=True)
        par.add_run().add_picture(str(ROOT / paths[0]), width=Cm(widths[0]))
    else:
        table = doc.add_table(rows=1, cols=len(paths))
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        remove_borders(table)
        for cell, path, w, tag in zip(table.rows[0].cells, paths, widths, "abcdef"):
            cell.width = Cm(w + 0.3)
            par = cell.paragraphs[0]
            par.alignment = WD_ALIGN_PARAGRAPH.CENTER
            set_spacing(par, before=4, after=0)
            par.add_run().add_picture(str(ROOT / path), width=Cm(w))
            lab = cell.add_paragraph()
            lab.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = lab.add_run(f"({tag})")
            r.font.size = Pt(9)
            set_spacing(lab, after=0)
    caption(doc, f"Fig. {number}.", cap)


def add_table(doc, lines: list[str]):
    cap = lines[0]
    m = re.match(r"(Table \d+\.)\s*(.*)", cap)
    caption(doc, m.group(1), m.group(2), keep_next=True)
    body = lines[1:]
    explicit = None
    if body and body[0].strip().startswith("widths:"):  # optional column widths in cm
        explicit = [float(w) for w in body[0].split(":", 1)[1].split(",")]
        body = body[1:]
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in body
            if ln.strip() and not re.match(r"^\|?\s*-{3}", ln.strip())]
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    ncol = len(rows[0])
    if explicit:
        assert len(explicit) == ncol, "widths: must give one width per column"
        widths = [Cm(w) for w in explicit]
    elif ncol == 2:
        widths = [Cm(8.6), Cm(8.4)]
    else:  # wide first column (criterion), equal narrow columns for the scores
        first = 8.6
        widths = [Cm(first)] + [Cm((17.0 - first) / (ncol - 1))] * (ncol - 1)
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            cell = table.cell(i, j)
            cell.width = widths[j]
            par = cell.paragraphs[0]
            add_inline(par, text, size=9, bold=(i == 0))
            set_spacing(par, after=0, line=1.0, keep_next=(i == 0))
            if i == 0:
                shade(cell._tc.get_or_add_tcPr(), "DCE4EE")
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


# --------------------------------------------------------------------------- markdown -> docx
FIG = re.compile(r"^!\[(?P<cap>.*)\]\((?P<paths>[^)]*)\)\{width=(?P<w>[^}]*)\}\s*$")


def build(text: str) -> Document:
    doc = setup_document()
    lines = text.splitlines()
    i, fig_no, in_refs = 0, 0, False
    para_buf: list[str] = []

    def flush():
        if para_buf:
            par = doc.add_paragraph()
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            add_inline(par, " ".join(para_buf))
            set_spacing(par, after=4)
            para_buf.clear()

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
            if kind == "table":
                add_table(doc, block)
            elif kind in ("subtitle", "authors"):
                par = doc.add_paragraph()
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                add_inline(par, content, size=10, italic=(kind == "subtitle"))
                set_spacing(par, after=2 if kind == "subtitle" else 8)
            elif kind == "abstract":
                par = doc.add_paragraph()
                par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                par.paragraph_format.left_indent = par.paragraph_format.right_indent = Cm(0.6)
                add_inline(par, content, size=9.5)
                set_spacing(par, after=6)
                shade(par._p.get_or_add_pPr(), "F1F4F8")
            elif kind == "note":  # footnote-style note (assumptions)
                par = doc.add_paragraph()
                par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                add_inline(par, content, size=8.5)
                set_spacing(par, before=2, after=4, line=1.0)
            elif kind == "refnote":
                par = doc.add_paragraph()
                add_inline(par, content, size=8.5, italic=True)
                set_spacing(par, after=3, keep_next=True)
            continue
        if s.startswith("# "):
            flush()
            par = doc.add_paragraph(style="Title")
            par.alignment = WD_ALIGN_PARAGRAPH.CENTER
            par.add_run(s[2:])
            set_spacing(par, after=4, line=1.0)
        elif s.startswith("## "):
            flush()
            in_refs = s[3:].strip() == "References"
            h = doc.add_heading(s[3:], level=1)
            set_spacing(h, before=8, after=3, keep_next=True)
        elif s.startswith("### "):
            flush()
            h = doc.add_heading(s[4:], level=2)
            set_spacing(h, before=5, after=2, keep_next=True)
        elif FIG.match(s):
            flush()
            m = FIG.match(s)
            fig_no += 1
            paths = [p.strip() for p in m["paths"].split(";")]
            widths = [float(w.strip().removesuffix("cm")) for w in m["w"].split(";")]
            add_figure(doc, fig_no, m["cap"], paths, widths)
        elif s.startswith("- "):
            flush()
            par = doc.add_paragraph(style="List Bullet")
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            add_inline(par, s[2:])
            set_spacing(par, after=1.5)
        elif in_refs and re.match(r"^\[\d+\] ", s):
            flush()
            par = doc.add_paragraph()
            par.paragraph_format.left_indent = Cm(0.75)
            par.paragraph_format.first_line_indent = Cm(-0.75)
            add_inline(par, s, size=7)
            set_spacing(par, after=0.5, line=1.0)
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pdf", action="store_true", help="also export report.pdf")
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
