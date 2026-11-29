"""Draw the electrical schematic of the Cold-Room Guardian ESP32 front-end.

The schematic follows the pin ``#define``s of
``firmware/cold_room_guardian/cold_room_guardian.ino`` and the component values of
``firmware/circuit/README.md`` and ``firmware/README.md`` (real-hardware notes):

- GPIO4: 1-Wire bus, 4 x DS18B20 (room, evaporator, condenser, ambient), 4.7 kOhm pull-up;
- GPIO15: door reed switch to GND, internal pull-up (``INPUT_PULLUP``);
- GPIO16: mains detect, 5 V USB charger on the room circuit, 12 kOhm / 18 kOhm divider (3.0 V);
- GPIO34: SCT-013-005 clamp (built-in burden) on a 2 x 10 kOhm + 10 uF mid-rail bias;
- GPIO26: compressor-enable output, LED + 220 Ohm (as in ``firmware/diagram.json``) and the
  input of the relay driver (transistor or relay module, type not fixed);
- 5V/VIN: backup supply (power bank or battery).

Outputs:

- ``docs/figures/schematic.svg`` and ``docs/figures/schematic.png`` (200 dpi, white background);
- ``results/fig0_schematic.png`` (same image, for the report).

With ``--out DIR`` all three files go to ``DIR`` instead.

Usage::

    python scripts/make_schematic.py
    python scripts/make_schematic.py --out /tmp/schem
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import schemdraw  # noqa: E402
import schemdraw.elements as elm  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIG_DIR = ROOT / "docs" / "figures"
RESULTS_DIR = ROOT / "results"
DPI = 200

# Pin numbers: must match the #defines of the firmware (checked by tests/test_schematic.py).
PIN_ONEWIRE = 4
PIN_DOOR = 15
PIN_MAINS = 16
PIN_CURRENT = 34
PIN_RELAY = 26

FS = 12          # font size of part labels
FS_PIN = 10      # font size of pin and net labels
OHM = "Ω"
TITLE = "Cold-Room Guardian — ESP32 front-end"
TEAM = "Team 7ARA YAGHORT"
DATE = "2026-11"


def ds18b20(d: schemdraw.Drawing, x: float, bus_y: float, ref: str, role: str) -> None:
    """Draw one DS18B20 probe as a 3-pin part hanging from the 1-Wire bus.

    Args:
        d: drawing to add to.
        x: x position of the DQ pin (on the bus).
        bus_y: y position of the bus line.
        ref: reference designator (U2..U5).
        role: probe role printed beside the part.
    """
    ic = elm.Ic(
        pins=[
            elm.IcPin(name="DQ", pin="2", side="top"),
            elm.IcPin(name="VDD", pin="3", side="right"),
            elm.IcPin(name="GND", pin="1", side="bottom"),
        ],
        size=(1.6, 1.6), leadlen=0.4, lsize=FS_PIN - 1, plblsize=FS_PIN - 2,
    )
    d.add(ic.at((x, bus_y - 1.0)).theta(0).anchor("DQ"))
    d.add(elm.Line().at((x, bus_y)).to(ic.DQ))
    d.add(elm.Dot().at((x, bus_y)))
    d.add(elm.Line().at(ic.VDD).right(0.5))
    d.add(elm.Vdd().label("3V3", fontsize=FS_PIN))
    d.add(elm.Ground().at(ic.GND))
    d.add(elm.Label().at((x - 1.05, ic.center[1])).label(
        f"{ref}\nDS18B20\n{role}", fontsize=FS_PIN, halign="right"))


def esp32(d: schemdraw.Drawing) -> elm.Ic:
    """Draw U1, the ESP32 DevKitC, with only the pins the firmware uses.

    Args:
        d: drawing to add to.

    Returns:
        The placed IC element; its pin anchors are named after the functions.
    """
    u1 = elm.Ic(
        pins=[
            elm.IcPin(name="", pin=f"GPIO{PIN_ONEWIRE} 1-Wire", side="top", slot="1/2",
                      anchorname="ONEWIRE"),
            elm.IcPin(name="", pin="3V3", side="top", slot="2/2", anchorname="V33"),
            elm.IcPin(name="5V/VIN", pin="5V", side="left", slot="2/2", anchorname="VIN"),
            elm.IcPin(name="MAINS", pin=f"GPIO{PIN_MAINS}", side="left", slot="1/2",
                      anchorname="MAINS"),
            elm.IcPin(name="CURRENT (ADC1)", pin=f"GPIO{PIN_CURRENT}", side="right",
                      slot="3/3", anchorname="CURRENT"),
            elm.IcPin(name="DOOR", pin=f"GPIO{PIN_DOOR}", side="right", slot="2/3",
                      anchorname="DOOR"),
            elm.IcPin(name="RELAY", pin=f"GPIO{PIN_RELAY}", side="right", slot="1/3",
                      anchorname="RELAY"),
            elm.IcPin(name="", pin="GND", side="bottom", anchorname="GND"),
        ],
        size=(5.0, 6.5), leadlen=0.8, lsize=FS, plblsize=FS_PIN,
    )
    d.add(u1.at((0, 0)).theta(0).anchor("center"))
    d.add(elm.Label().at((0, 1.0)).label("U1", fontsize=FS + 2))
    d.add(elm.Label().at((0, 0.0)).label("ESP32\nDevKitC v4", fontsize=FS))
    d.add(elm.Vdd().at(u1.V33).label("3V3", fontsize=FS_PIN))
    d.add(elm.Ground().at(u1.GND))
    return u1


def one_wire(d: schemdraw.Drawing, u1: elm.Ic) -> None:
    """Draw the 1-Wire bus: R1 pull-up and the four DS18B20 probes on GPIO4.

    Args:
        d: drawing to add to.
        u1: the placed ESP32.
    """
    gx, gy = u1.ONEWIRE
    bus_y = gy + 5.5
    d.add(elm.Line().at((gx, gy)).to((gx, bus_y)))
    d.add(elm.Dot().at((gx, bus_y)))
    left, right = -12.5, 13.5
    d.add(elm.Line().at((left, bus_y)).to((right, bus_y)))
    d.add(elm.Label().at((left, bus_y + 0.45)).label(
        f"1-Wire bus (GPIO{PIN_ONEWIRE})", fontsize=FS_PIN, halign="left"))
    r1x = gx + 2.2
    d.add(elm.Dot().at((r1x, bus_y)))
    d.add(elm.Resistor().at((r1x, bus_y)).up(2.4)
          .label(f"R1\n4.7 k{OHM}", loc="bottom", fontsize=FS))
    d.add(elm.Vdd().label("3V3", fontsize=FS_PIN))
    for x, ref, role in ((-9.0, "U2", "room"), (-4.8, "U3", "evaporator"),
                         (7.5, "U4", "condenser"), (12.0, "U5", "ambient")):
        ds18b20(d, x, bus_y, ref, role)


def supply_and_mains(d: schemdraw.Drawing, u1: elm.Ic) -> None:
    """Draw the backup supply on 5V/VIN and the mains-detect divider on GPIO16.

    Args:
        d: drawing to add to.
        u1: the placed ESP32.
    """
    vx, vy = u1.VIN
    bx = vx - 3.0
    d.add(elm.Line().at((vx, vy)).to((bx, vy)))
    d.add(elm.Battery().at((bx, vy)).down(2.6)
          .label("BT1  power bank\nor battery, 5 V USB\n(backup supply)", loc="bottom",
                 fontsize=FS))
    d.add(elm.Ground())

    mx, my = u1.MAINS
    node = (mx - 2.0, my)
    d.add(elm.Line().at((mx, my)).to(node))
    d.add(elm.Dot().at(node))
    d.add(elm.Resistor().at(node).down(2.6).label(f"R3\n18 k{OHM}", loc="bottom", fontsize=FS))
    d.add(elm.Ground())
    r2 = elm.Resistor().at(node).left(3.0).label(f"R2\n12 k{OHM}", fontsize=FS)
    d.add(r2)
    px = r2.end[0] - 0.8
    d.add(elm.Line().at(r2.end).to((px, my)))
    d.add(elm.SourceV().at((px, my - 2.6)).up(2.6).label("PS1\n5 V", loc="top", fontsize=FS))
    d.add(elm.Ground().at((px, my - 2.6)))
    d.add(elm.Label().at((px + 0.6, my - 4.3)).label(
        "PS1: 5 V USB charger\non the room circuit", fontsize=FS_PIN, halign="center"))
    d.add(elm.Label().at((node[0] + 0.15, my + 0.45)).label(
        "3.0 V", fontsize=FS_PIN, halign="left"))


def current_clamp(d: schemdraw.Drawing, u1: elm.Ic) -> None:
    """Draw the SCT-013-005 clamp and its mid-rail bias network on GPIO34.

    Args:
        d: drawing to add to.
        u1: the placed ESP32.
    """
    cx, cy = u1.CURRENT
    d.add(elm.Line().at((cx, cy)).right(1.2))
    ct = elm.SourceSin().right(3.0).label("CT1  SCT-013-005\n5 A rms → 1 V rms",
                                           fontsize=FS)
    d.add(ct)
    bias = (ct.end[0] + 2.0, cy)
    d.add(elm.Line().at(ct.end).to(bias))
    d.add(elm.Dot().at(bias))
    d.add(elm.Resistor().at(bias).up(2.4).label(f"R4\n10 k{OHM}", loc="bottom", fontsize=FS))
    d.add(elm.Vdd().label("3V3", fontsize=FS_PIN))
    d.add(elm.Resistor().at(bias).down(2.4).label(f"R5\n10 k{OHM}", loc="bottom", fontsize=FS))
    d.add(elm.Ground())
    cnode = (bias[0] + 3.0, cy)
    d.add(elm.Line().at(bias).to(cnode))
    d.add(elm.Capacitor().at(cnode).down(2.4).label("C1\n10 µF", loc="bottom",
                                                  fontsize=FS))
    d.add(elm.Ground())
    d.add(elm.Label().at((bias[0] + 0.2, cy + 0.45)).label(
        "1.65 V", fontsize=FS_PIN, halign="left"))


def door_and_relay(d: schemdraw.Drawing, u1: elm.Ic) -> None:
    """Draw the door reed switch on GPIO15 and the relay output on GPIO26.

    Args:
        d: drawing to add to.
        u1: the placed ESP32.
    """
    sx, sy = u1.DOOR
    jx = sx + 1.4
    d.add(elm.Line().at((sx, sy)).to((jx, sy)))
    d.add(elm.Dot().at((jx, sy)))
    d.add(elm.Resistor().at((jx, sy)).up(1.4).linestyle("--").color("gray")
          .label("internal pull-up of U1\n(INPUT_PULLUP)", loc="bottom",
                 fontsize=FS_PIN - 1, color="gray"))
    d.add(elm.Vdd().color("gray").label("3V3", fontsize=FS_PIN, color="gray"))
    sw = elm.SwitchReed().at((jx, sy)).right(2.4).label(
        "SW1  reed switch\nclosed = door closed", loc="bottom", fontsize=FS)
    d.add(sw)
    d.add(elm.Line().at(sw.end).right(0.6))
    d.add(elm.Ground())

    ox, oy = u1.RELAY
    tap = (ox + 1.4, oy)
    d.add(elm.Line().at((ox, oy)).to(tap))
    d.add(elm.Dot().at(tap))
    d.add(elm.Resistor().at(tap).down(2.4).label(f"R6\n220 {OHM}", loc="bottom", fontsize=FS))
    d.add(elm.LED().down(2.4).label("D1\ngreen LED", loc="top", fontsize=FS))
    d.add(elm.Ground())
    d.add(elm.Line().at(tap).right(3.6))
    d.add(elm.Dot(open=True).label("J1  relay driver IN\n(contactor enable)", loc="right",
                                   fontsize=FS_PIN, halign="left"))


def title_block(d: schemdraw.Drawing, x0: float, y0: float) -> None:
    """Draw the title block with its lower-right corner at (x0, y0).

    Args:
        d: drawing to add to.
        x0: x of the lower-right corner.
        y0: y of the lower-right corner.
    """
    w, h, mid = 7.8, 2.0, 0.9
    corners = [(x0 - w, y0), (x0, y0), (x0, y0 + h), (x0 - w, y0 + h), (x0 - w, y0)]
    for a, b in zip(corners, corners[1:]):
        d.add(elm.Line().at(a).to(b))
    d.add(elm.Line().at((x0 - w, y0 + mid)).to((x0, y0 + mid)))
    d.add(elm.Line().at((x0 - 2.6, y0)).to((x0 - 2.6, y0 + mid)))
    d.add(elm.Label().at((x0 - w / 2, y0 + (h + mid) / 2)).label(TITLE, fontsize=FS))
    d.add(elm.Label().at((x0 - w + 0.25, y0 + mid / 2)).label(
        TEAM, fontsize=FS_PIN, halign="left"))
    d.add(elm.Label().at((x0 - 1.3, y0 + mid / 2)).label(DATE, fontsize=FS_PIN))


def build() -> schemdraw.Drawing:
    """Build the whole schematic.

    Returns:
        The finished drawing (not yet saved).
    """
    schemdraw.use("matplotlib")
    d = schemdraw.Drawing(show=False, transparent=False)
    d.config(unit=2.4, fontsize=FS, bgcolor="white", lw=1.2)
    u1 = esp32(d)
    one_wire(d, u1)
    supply_and_mains(d, u1)
    current_clamp(d, u1)
    door_and_relay(d, u1)
    box = d.get_bbox()
    title_block(d, box.xmax, box.ymin)
    return d


def make(out_dir: Path, results_dir: Path) -> list[Path]:
    """Draw the schematic and write the SVG and PNG files.

    Args:
        out_dir: folder for ``schematic.svg`` and ``schematic.png``.
        results_dir: folder for ``fig0_schematic.png``.

    Returns:
        The paths written.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    d = build()
    svg = out_dir / "schematic.svg"
    png = out_dir / "schematic.png"
    d.save(str(svg), transparent=False)
    d.save(str(png), transparent=False, dpi=DPI)
    copy = results_dir / "fig0_schematic.png"
    shutil.copyfile(png, copy)
    return [svg, png, copy]


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point.

    Args:
        argv: arguments (default: ``sys.argv[1:]``).

    Returns:
        Exit code 0.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=None,
                        help="folder for all three files (default: docs/figures and results/)")
    args = parser.parse_args(argv)
    if args.out is None:
        paths = make(FIG_DIR, RESULTS_DIR)
    else:
        paths = make(args.out, args.out)
    for p in paths:
        print(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
