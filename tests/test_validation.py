"""Bench-scale fits of the literature curves and room-scale checks against published ranges."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from coldroom import validation
from coldroom.config import ROOM

LIT = Path(__file__).resolve().parents[1] / "data" / "literature"


@pytest.fixture(scope="module")
def ds() -> pd.DataFrame:
    """Group 3's literature dataset (committed verbatim copy)."""
    return validation.load_dataset(LIT / "groupe3_dataset.csv")


@pytest.fixture(scope="module")
def bench(ds: pd.DataFrame) -> pd.DataFrame:
    """Bench-scale validation table (one row per type B / C curve)."""
    return validation.bench_validation(ds)


def test_fit_recovers_synthetic() -> None:
    t = np.linspace(0.0, 10.0, 200)
    T = 25.0 - (25.0 - 3.0) * np.exp(-t / 7.4)
    fit = validation.fit_warming(t, T, 25.0)
    assert fit.tau_h == pytest.approx(7.4, rel=0.01)
    assert fit.T0_C == pytest.approx(3.0, abs=0.01)
    assert fit.T_inf_C == 25.0
    assert fit.rmse_C < 1e-6 and fit.r2 > 0.999999 and fit.n == 200


def test_fit_free_ambient_recovers_synthetic() -> None:
    t = np.linspace(0.0, 20.0, 300)
    T = 18.0 - (18.0 + 20.0) * np.exp(-t / 3.0)
    fit = validation.fit_warming(t, T, None)
    assert fit.tau_h == pytest.approx(3.0, rel=0.01)
    assert fit.T_inf_C == pytest.approx(18.0, abs=0.05)


def test_fit_pcm_recovers_synthetic() -> None:
    t = np.linspace(0.0, 6.0, 120)
    T = validation.pcm_curve(t, T0_C=2.0, tau_h=0.6, C_J_per_K=24e3, hp_W_per_K=2.0,
                             T_amb_C=20.0, m_pcm_kg=0.6)
    fit = validation.fit_pcm(t, T, 20.0, 0.6)
    assert fit["tau_h"] == pytest.approx(0.6, rel=0.05)
    assert fit["hp_W_per_K"] == pytest.approx(2.0, rel=0.10)
    assert fit["rmse_C"] < 0.05


def test_every_curve_exported_with_source(ds: pd.DataFrame, tmp_path: Path) -> None:
    cat = validation.export_curves(ds, tmp_path)
    ids = ds.curve_id.dropna().unique()
    assert len(cat) == len(ids) == 19
    assert set(cat.curve_id) == set(ids)
    for col in ("source_short", "link", "ref_ieee", "where_in_source"):
        assert cat[col].fillna("").str.strip().ne("").all(), col
    for cid in ids:
        curve = pd.read_csv(tmp_path / f"{cid}.csv")
        assert list(curve.columns) == ["time_h", "value", "unit"]
        assert len(curve) == int((ds.curve_id == cid).sum())


def test_committed_files_match_dataset(ds: pd.DataFrame, tmp_path: Path) -> None:
    cat = validation.export_curves(ds, tmp_path)
    committed = pd.read_csv(LIT / "data_catalogue.csv")
    pd.testing.assert_frame_equal(cat.reset_index(drop=True), committed, check_dtype=False)
    for cid in cat.curve_id:
        assert (tmp_path / f"{cid}.csv").read_bytes() == (LIT / "curves" / f"{cid}.csv").read_bytes()


def test_bench_validation_runs(ds: pd.DataFrame, bench: pd.DataFrame) -> None:
    bc = ds[ds.data_type.isin(["B", "C"])].curve_id.dropna().unique()
    assert set(bench.curve_id) == set(bc)
    b = bench[bench.data_type == "B"]
    assert len(b) == 5
    assert np.isfinite(b.rmse_C).all() and (b.r2 > 0.9).all()
    assert bench.source_short.fillna("").ne("").all()


def test_cycling_curve_not_fitted(bench: pd.DataFrame) -> None:
    row = bench.set_index("curve_id").loc["KY22-F2-water_600mL"]
    assert not row.fitted and np.isnan(row.rmse_C)


def test_pcm_model_beats_first_order_on_water_curves(bench: pd.DataFrame) -> None:
    water = bench[bench.pcm_fitted]
    assert len(water) == 4
    assert (water.pcm_rmse_C < water.rmse_C).all()
    # physical sign: the ice slows the warming, so the apparent first-order tau is longer than
    # the room tau C/UA of the PCM model
    assert (water.pcm_tau_h < water.tau_h).all()


def test_every_ref_resolves_to_ref_map(ds: pd.DataFrame, bench: pd.DataFrame) -> None:
    ref_map = validation.load_ref_map()
    assert ref_map.final_ref.is_unique
    assert not ref_map.duplicated(["source_short", "full_citation_ieee", "link"]).any()
    for col in ("group3_ref", "research_ref"):
        used = ref_map[col][ref_map[col] != ""]
        assert used.is_unique, col
    # research.md numbers are kept, Group 3-only sources follow from [43]
    research = ref_map[ref_map.research_ref != ""]
    assert (research.final_ref == research.research_ref).all() and len(research) == 42
    assert set(ref_map.final_ref) == {f"[{k}]" for k in range(1, len(ref_map) + 1)}
    assert set(ds.ref_ieee.dropna()) <= set(ref_map.group3_ref)
    cat = pd.read_csv(LIT / "data_catalogue.csv")
    for g3, final in zip(cat.ref_ieee, cat.final_ref):
        assert validation.to_final_ref(g3, ref_map, "group3_ref") == final
    assert (bench.final_ref != "").all()
    ranges = pd.read_csv(LIT / "walkin_ranges.csv", dtype=str, keep_default_na=False)
    for ref, final in zip(ranges.ref, ranges.final_ref):
        assert validation.to_final_ref(ref, ref_map, "research_ref") == final
    assert validation.cite("[43]", ref_map) == "Kiran-Yildirim 2022 [43]"
    assert validation.cite("[27]", ref_map) == "STEG n.d. [27]"            # unknown year: no date


def test_room_checks(ds: pd.DataFrame) -> None:
    research = pd.read_csv(LIT / "walkin_ranges.csv")
    rc = validation.room_checks(ROOM, research).set_index("check_id")
    assert len(rc) == len(research)
    nf = rc[rc.kind == "not_found"]
    assert len(nf) >= 5 and (nf.verdict == "not found").all()
    assert (rc[rc.kind != "not_found"].ref.fillna("").ne("")).all()
    assert rc.loc["ua_iir_example", "twin_value"] == ROOM.UA
    assert rc.loc["ua_iir_example", "verdict"] == "comparable"       # 15 vs 17.6 W/K, -15 %
    assert rc.loc["autonomy_empty_walkin", "verdict"] == "comparable"
    assert rc.loc["qc_walkin_examples", "verdict"] == "below"
    assert rc.loc["limit_uk_chill", "verdict"] == "meets"
    assert rc.loc["inrush_lra_ratio", "verdict"] == "not modelled"
