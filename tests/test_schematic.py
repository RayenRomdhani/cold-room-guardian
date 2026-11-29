"""Tests for scripts/make_schematic.py: files written and pins equal to the firmware."""

from __future__ import annotations

import csv
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "make_schematic.py"
INO = ROOT / "firmware" / "cold_room_guardian" / "cold_room_guardian.ino"


def test_script_writes_files(tmp_path: Path) -> None:
    """The script writes the SVG and the two PNGs into --out, all non-empty."""
    subprocess.run([sys.executable, str(SCRIPT), "--out", str(tmp_path)],
                   check=True, cwd=ROOT, capture_output=True, text=True)
    for name in ("schematic.svg", "schematic.png", "fig0_schematic.png"):
        path = tmp_path / name
        assert path.exists(), name
        assert path.stat().st_size > 1000, name
    png = (tmp_path / "schematic.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert png == (tmp_path / "fig0_schematic.png").read_bytes()
    assert "<svg" in (tmp_path / "schematic.svg").read_text(encoding="utf-8")


def test_pins_match_firmware() -> None:
    """The pin constants of the schematic equal the #defines of the sketch."""
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import make_schematic as ms
    finally:
        sys.path.pop(0)
    text = INO.read_text(encoding="utf-8")
    defines = {m.group(1): int(m.group(2))
               for m in re.finditer(r"^#define (PIN_\w+) (\d+)", text, re.M)}
    assert defines == {
        "PIN_ONEWIRE": ms.PIN_ONEWIRE,
        "PIN_DOOR": ms.PIN_DOOR,
        "PIN_MAINS": ms.PIN_MAINS,
        "PIN_CURRENT": ms.PIN_CURRENT,
        "PIN_RELAY": ms.PIN_RELAY,
    }


def test_bom_has_no_invented_prices() -> None:
    """The BOM lists every reference and leaves the price column empty."""
    with open(ROOT / "docs" / "figures" / "bom.csv", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    refs = {r["ref"] for r in rows}
    assert {"U1", "U2-U5", "R1", "R2", "R3", "R4-R5", "R6", "C1", "CT1", "SW1",
            "D1", "J1", "BT1", "PS1"} <= refs
    assert all(r["unit_price_TND"] == "" for r in rows)
