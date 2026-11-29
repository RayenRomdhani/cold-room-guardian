"""Make a Falstad CircuitJS share link from a CircuitJS text export.

CircuitJS opens ``https://www.falstad.com/circuit/circuitjs.html?ctz=<data>``, where ``<data>`` is
``LZString.compressToEncodedURIComponent(circuit_text)`` (CircuitJS ``CirSim.java`` reads the
``ctz`` query parameter with ``decompressFromEncodedURIComponent``).

``compress_to_encoded_uri_component`` is a port of lz-string 1.4.4 by Pieroxy (MIT licence,
https://github.com/pieroxy/lz-string): the ``_compress`` routine with 6 bits per output character
and the URI-safe alphabet. JavaScript strings are UTF-16, so the input is processed as UTF-16 code
units to give the same output as the JavaScript library for any text.

Usage:
    python scripts/circuitjs_link.py firmware/circuit/analog_frontend.circuitjs.txt
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

URI_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-$"
CIRCUITJS_BASE = "https://www.falstad.com/circuit/circuitjs.html?ctz="


def _utf16_units(text: str) -> list[str]:
    """Split ``text`` into UTF-16 code units (one str of length 1 each), as JavaScript sees it."""
    raw = text.encode("utf-16-le", "surrogatepass")
    return [chr(int.from_bytes(raw[i:i + 2], "little")) for i in range(0, len(raw), 2)]


def _compress(units: list[str], bits_per_char: int, get_char_from_int) -> str:
    """lz-string ``_compress`` (LZW variant with a growing code width)."""
    dictionary: dict[str, int] = {}
    to_create: set[str] = set()
    w = ""
    enlarge_in = 2
    dict_size = 3
    num_bits = 2
    data: list[str] = []
    data_val = 0
    data_position = 0

    def write_bits(value: int, n: int) -> None:
        """Write ``n`` bits of ``value``, least significant first (lz-string bit order)."""
        nonlocal data_val, data_position
        for _ in range(n):
            data_val = (data_val << 1) | (value & 1)
            if data_position == bits_per_char - 1:
                data_position = 0
                data.append(get_char_from_int(data_val))
                data_val = 0
            else:
                data_position += 1
            value >>= 1

    def emit_w() -> None:
        """Output phrase ``w``: a new literal (marker 0 or 1 + 8/16 bits) or its dictionary code."""
        nonlocal enlarge_in, num_bits
        if w in to_create:
            code = ord(w[0])
            if code < 256:
                write_bits(0, num_bits)
                write_bits(code, 8)
            else:
                write_bits(1, num_bits)
                write_bits(code, 16)
            enlarge_in -= 1
            if enlarge_in == 0:
                enlarge_in = 1 << num_bits
                num_bits += 1
            to_create.discard(w)
        else:
            write_bits(dictionary[w], num_bits)
        enlarge_in -= 1
        if enlarge_in == 0:
            enlarge_in = 1 << num_bits
            num_bits += 1

    for c in units:
        if c not in dictionary:
            dictionary[c] = dict_size
            dict_size += 1
            to_create.add(c)
        wc = w + c
        if wc in dictionary:
            w = wc
        else:
            emit_w()
            dictionary[wc] = dict_size
            dict_size += 1
            w = c

    if w != "":
        emit_w()

    # end of stream marker
    write_bits(2, num_bits)

    # flush the last character
    while True:
        data_val <<= 1
        if data_position == bits_per_char - 1:
            data.append(get_char_from_int(data_val))
            break
        data_position += 1
    return "".join(data)


def compress_to_encoded_uri_component(text: str) -> str:
    """Python port of ``LZString.compressToEncodedURIComponent``."""
    if text == "":
        return ""
    return _compress(_utf16_units(text), 6, lambda a: URI_ALPHABET[a])


def circuitjs_url(circuit_text: str) -> str:
    """Share link that opens ``circuit_text`` in the Falstad CircuitJS web app."""
    return CIRCUITJS_BASE + compress_to_encoded_uri_component(circuit_text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("circuit", type=Path, help="CircuitJS text export (.txt)")
    args = ap.parse_args(argv)
    print(circuitjs_url(args.circuit.read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
