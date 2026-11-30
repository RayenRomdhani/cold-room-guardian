"""``scripts/run_all.py --quick`` regenerates every figure, table and headline number."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
FIGURES = ("fig1_asis_tobe", "fig2_normal_vs_theory", "fig3_fault_scenarios", "fig4_detection_campaign",
           "fig5_pcm_power_cut", "fig6_safetime_vs_truth", "fig7_literature_validation",
           "fig8_staggered_restart", "fig9_impact")
TABLES = ("table_key_results", "table_detection", "table_safetime", "table_pcm", "table_validation",
          "table_restart", "table_impact")
#: Headline numbers the report and the slides quote (a subset; run_all writes more).
KEYS = ("detection_rate_rules_refrigerant_leak", "false_alarms_rules_test", "false_alarms_rules_test_ub95_per_7d",
        "food_safe_time_8C_no_pcm_min", "pcm_gain_8C_pcm_6kg_min", "forecast_bias_8C_no_pcm_min",
        "fallback_ambient_bias_8C_no_pcm_min", "restart_peak_simultaneous_A", "restart_peak_reduction_pct",
        "impact_poster_unit_payback_months", "impact_twin_room_payback_months", "break_even_stock_value_TND",
        "bench_fit_rmse_min_C", "bench_fit_rmse_max_C", "detection_rules_refrigerant_leak_onset_12h_label",
        "detection_rules_refrigerant_leak_onset_12h_48h_window_label", "leak_loss_at_detection_median_pct",
        "forecast_band_8C_pcm_6kg_summary")


@pytest.mark.slow
def test_run_all_quick(tmp_path: Path) -> None:
    results, generated = tmp_path / "results", tmp_path / "generated"
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "run_all.py"), "--quick",
                           "--results", str(results), "--generated", str(generated)],
                          capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert proc.returncode == 0, proc.stderr[-3000:]
    for name in FIGURES:
        assert (results / f"{name}.png").stat().st_size > 10_000, name
    for name in TABLES:
        assert len(pd.read_csv(results / f"{name}.csv")) > 0, name
    key = pd.read_csv(results / "table_key_results.csv")
    assert {"quantity", "value", "unit", "source"} <= set(key.columns)
    assert "key results" in proc.stdout.lower()
    numbers = json.loads((results / "key_numbers.json").read_text(encoding="utf-8"))
    for k in KEYS:
        assert {"value", "unit", "description", "source"} <= set(numbers[k]), k
    assert numbers["false_alarms_rules_test"]["value"] >= 0
    assert numbers["break_even_stock_value_TND"]["value"] > 0
    assert {"normal.csv", "power_cut.csv", "pcm_6kg.csv"} <= {p.name for p in generated.glob("*.csv")}
    # the twin-room saving is an upper bound, so its payback is a lower bound
    assert "LOWER bound" in numbers["impact_twin_room_payback_months"]["description"]
    # every leak row of the key table carries its onset and window (never the bare pooled rate)
    leak = key[key.quantity.str.contains("leak detected")]
    assert len(leak) >= 2 and leak.quantity.str.contains("onset").all()
    assert "/" in leak.value.iloc[0]
    margins = json.loads((results / "safetime_margins.json").read_text(encoding="utf-8"))
    assert {"description", "source", "no_pcm", "pcm_6kg"} <= set(margins)
    band = margins["pcm_6kg"]["8"]
    assert {"margin_lo_min", "margin_hi_min", "coverage", "n"} <= set(band) and band["n"] > 0
