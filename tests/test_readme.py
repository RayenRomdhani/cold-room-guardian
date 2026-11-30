"""README.md is in sync with the results (``scripts/make_readme_table.py``).

The key-results table, its reading notes and the reference list of the README are generated from
``results/table_key_results.csv``, ``results/key_numbers.json``, ``results/table_validation.csv``
and ``data/literature/ref_map.csv``. If a new ``run_all.py`` changes a number, this test fails
until ``python scripts/make_readme_table.py`` is run again.
"""
from __future__ import annotations

import importlib.util
import json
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
