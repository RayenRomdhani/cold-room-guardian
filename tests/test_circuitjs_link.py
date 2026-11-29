"""CircuitJS share link (``scripts/circuitjs_link.py``).

The script ports ``LZString.compressToEncodedURIComponent`` (lz-string, MIT). This test checks
it with an independent decoder written here from the same public algorithm
(``decompressFromEncodedURIComponent``), so a bug in the encoder cannot hide behind the same
bug in a shared helper.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
CIRCUIT = ROOT / "firmware" / "circuit" / "analog_frontend.circuitjs.txt"
README = ROOT / "firmware" / "circuit" / "README.md"
URI_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-$"


def _link() -> ModuleType:
    """Import ``scripts/circuitjs_link.py`` (the scripts folder is not a package)."""
    spec = importlib.util.spec_from_file_location("circuitjs_link",
                                                  ROOT / "scripts" / "circuitjs_link.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _decompress(compressed: str) -> str:
    """Independent port of lz-string ``decompressFromEncodedURIComponent`` (6 bits per char)."""
    if compressed == "":
        return ""
    compressed = compressed.replace(" ", "+")
    data = [URI_ALPHABET.index(ch) for ch in compressed]
    reset_value = 32
    pos, val, index = reset_value, data[0], 1

    def read_bits(n: int) -> int:
        nonlocal pos, val, index
        bits, power, maxpower = 0, 1, 1 << n
        while power != maxpower:
            resb = val & pos
            pos >>= 1
            if pos == 0:
                pos = reset_value
                val = data[index] if index < len(data) else 0
                index += 1
            bits |= (1 if resb > 0 else 0) * power
            power <<= 1
        return bits

    dictionary: dict[int, str] = {0: "0", 1: "1", 2: "2"}
    enlarge_in, dict_size, num_bits = 4, 4, 3

    first = read_bits(2)
    if first == 0:
        c = chr(read_bits(8))
    elif first == 1:
        c = chr(read_bits(16))
    else:
        return ""
    dictionary[3] = c
    w = c
    result = [c]
    while True:
        if index > len(data):
            return ""
        cc = read_bits(num_bits)
        if cc == 0:
            dictionary[dict_size] = chr(read_bits(8))
            dict_size += 1
            cc = dict_size - 1
            enlarge_in -= 1
        elif cc == 1:
            dictionary[dict_size] = chr(read_bits(16))
            dict_size += 1
            cc = dict_size - 1
            enlarge_in -= 1
        elif cc == 2:
            return "".join(result)
        if enlarge_in == 0:
            enlarge_in = 1 << num_bits
            num_bits += 1
        if cc in dictionary:
            entry = dictionary[cc]
        elif cc == dict_size:
            entry = w + w[0]
        else:
            raise ValueError("corrupt lz-string stream")
        result.append(entry)
        dictionary[dict_size] = w + entry[0]
        dict_size += 1
        enlarge_in -= 1
        w = entry
        if enlarge_in == 0:
            enlarge_in = 1 << num_bits
            num_bits += 1


SAMPLES = [
    "a",
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "abababababababab",
    "Hello, world!",
    "$ 1 0.00001 10.2 50 5 50 5e-11\nr 0 0 0 64 0 10000\n",
    "TOBEORNOTTOBEORTOBEORNOT#",
    "unicode: µF Ω °C é ü 中文",
    # pseudo-random printable text: thousands of dictionary entries, so codes grow past 12 bits
    "".join(chr(32 + (i * 2654435761 >> 7) % 95) for i in range(20000)),
]


@pytest.mark.parametrize("text", SAMPLES, ids=[f"s{i}" for i in range(len(SAMPLES))])
def test_round_trip(text):
    enc = _link().compress_to_encoded_uri_component(text)
    assert enc and set(enc) <= set(URI_ALPHABET)
    assert _decompress(enc) == text


# A link produced by the JavaScript lz-string library: the ``ctz`` value of the "equivalent
# circuit" link in circuitjs1 ``war/crystal.html`` (https://github.com/sharpie7/circuitjs1).
JS_VECTOR = ("CQAgjCCsCmC0YTAJgHQAZJqWgzADmSQBYw8BOSKS6tAKAGMRi0nIA2JvPVjlslMgHYkcMERBp0aMLQA2nbknYgcODk"
             "t4SpSiQyZEWSYirzij4wyjxtBZO-Yd28oiJLTTaAJxVqeJs8osbChEtADu-kzG+AG84fqGxsx+dBHJ5uCC6sapkRl"
             "ERIo5tEA")


def test_matches_javascript_library_output():
    """Re-encoding the decoded CircuitJS example gives the JavaScript library's exact string."""
    text = _decompress(JS_VECTOR)
    assert text.startswith("$ 1 5e-11 ")
    assert _link().compress_to_encoded_uri_component(text) == JS_VECTOR


def test_empty_string():
    assert _link().compress_to_encoded_uri_component("") == ""


def test_circuit_file_round_trips_and_link_shape():
    mod = _link()
    text = CIRCUIT.read_text(encoding="utf-8")
    url = mod.circuitjs_url(text)
    prefix = "https://www.falstad.com/circuit/circuitjs.html?ctz="
    assert url.startswith(prefix)
    assert _decompress(url[len(prefix):]) == text


def test_readme_holds_current_link():
    """The link printed in the circuit README matches the committed circuit file."""
    mod = _link()
    url = mod.circuitjs_url(CIRCUIT.read_text(encoding="utf-8"))
    assert url in README.read_text(encoding="utf-8")


def test_circuit_file_format():
    """First line is the CircuitJS options line; every element line starts with a known type."""
    lines = CIRCUIT.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("$ ")
    known = {"r", "c", "v", "R", "w", "g", "O", "p", "s", "x", "207", "o"}
    for line in lines[1:]:
        assert line.split(" ")[0] in known, line
    assert "\r" not in CIRCUIT.read_bytes().decode("utf-8")
