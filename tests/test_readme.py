"""README.md is in sync with the results (``scripts/make_readme_table.py``).

The key-results table, its reading notes and the reference list of the README are generated from
``results/table_key_results.csv``, ``results/key_numbers.json``, ``results/table_validation.csv``
and ``data/literature/ref_map.csv``. If a new ``run_all.py`` changes a number, this test fails
until ``python scripts/make_readme_table.py`` is run again.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"


def _script() -> ModuleType:
    """Import ``scripts/make_readme_table.py`` (the scripts folder is not a package)."""
    spec = importlib.util.spec_from_file_location("make_readme_table",
                                                  ROOT / "scripts" / "make_readme_table.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _script()


@pytest.fixture(scope="module")
def readme() -> str:
    return README.read_text(encoding="utf-8")


def test_key_results_block_equals_script_output(script, readme):
    assert script.extract_block(readme, "KEY-RESULTS") == script.key_results_table()


def test_headline_block_equals_script_output(script, readme):
    assert script.extract_block(readme, "HEADLINE") == script.headline()


def test_headline_is_short_and_quotes_leak_per_onset(script):
    kn = json.loads((ROOT / "results" / "key_numbers.json").read_text(encoding="utf-8"))
    bullets = [line for line in script.headline().splitlines() if line.startswith("- ")]
    assert 5 <= len(bullets) <= 7
    text = script.headline()
    for key in ("detection_rules_refrigerant_leak_onset_12h_label",
                "detection_rules_refrigerant_leak_onset_24h_label"):
        assert kn[key]["value"] in text
    assert f"{kn['false_alarms_rules_test_ub95_per_7d']['value']:.2f}" in text


def test_top_half_has_no_hand_typed_numbers(script, readme):
    """Above the first collapsible section, numbers appear only inside the generated headline."""
    top = readme.split("<details>")[0]
    start, end = script.BLOCKS["HEADLINE"]
    top = top[: top.index(start)] + top[top.index(end) + len(end):]
    top = re.sub(r"```.*?```", "", top, flags=re.S)          # code and Mermaid blocks
    top = re.sub(r"\([^)]*\)|<!--.*?-->", "", top, flags=re.S)  # link targets, comments
    top = re.sub(r"(?m)^\s*\d+\.\s", "", top)                    # ordered-list markers
    assert re.findall(r"(?<![\w/.-])\d+(?:[.,]\d+)?(?![\w/])", top) == []


def test_no_phase_3_and_no_placeholders(readme):
    assert "phase 3" not in readme.lower()
    assert "<Member" not in readme


@pytest.mark.parametrize("name", ["READING-NOTES", "REFERENCES"])
def test_other_generated_blocks_equal_script_output(script, readme, name):
    assert script.extract_block(readme, name) == script.blocks()[name]


def test_render_is_idempotent(script, readme):
    assert script.render(readme) == readme


def test_every_key_result_row_is_in_the_readme(readme):
    table = pd.read_csv(ROOT / "results" / "table_key_results.csv", dtype=str,
                        keep_default_na=False, encoding="utf-8")
    for row in table.itertuples(index=False):
        assert f"`{row.key}`" in readme


def test_leak_pooled_rate_never_alone(readme):
    """The pooled leak detection rate is only quoted next to the per-onset rows."""
    kn = json.loads((ROOT / "results" / "key_numbers.json").read_text(encoding="utf-8"))
    pooled = kn["detection_rules_refrigerant_leak_label"]["value"]
    noon = kn["detection_rules_refrigerant_leak_onset_12h_label"]["value"]
    night = kn["detection_rules_refrigerant_leak_onset_24h_label"]["value"]
    for line in readme.splitlines():
        if pooled in line:
            assert noon in line and night in line, line


def test_readme_has_lf_line_endings():
    assert b"\r\n" not in README.read_bytes()
