"""Annual energy, cost, CO2 and payback of the monitor, in two scenarios, with every input labelled.

Scenarios (ruling of the task ledger):

* ``poster unit``: the Phase 1 poster assumptions as given (3 kW unit, duty 0.60, 10 % saved by
  early fault detection), all ASSUMPTIONS from the poster.
* ``twin room``: the room of the v2 twin. Its daily energy (normal and with a fouled condenser)
  comes from :func:`coldroom.twin_v2.simulate_batch`; the saving is the fouling penalty avoided
  by cleaning the condenser early. How long fouling goes unnoticed without the monitor is an
  ASSUMPTION (``ImpactScenarioParams.fouled_unnoticed_days``).

Product loss avoided per cut is an ASSUMPTION (stock value of the room): research.md 5c found no
published food-loss figure for the 2026 cuts.
"""
from __future__ import annotations

import pandas as pd

from coldroom import twin_v2
from coldroom.config import IMPACT, IMPACT_SCENARIOS, ROOM, ImpactAssumptions, ImpactScenarioParams

COLUMNS = ["scenario", "quantity", "value", "unit", "formula", "source"]
POSTER, TWIN = "poster unit", "twin room"
_SRC_TARIFF = "STEG BT non-residential tariff, research.md 5a, refs [26],[27]"
_SRC_CO2 = "IEA 2023 grid factor via EPIC Deploy 2026, research.md 5b, ref [30]"
_SRC_DEVICE = "ASSUMPTION: device cost, upper end of the 100-150 TND brief range"
_SRC_PRODUCT = ("ASSUMPTION, NOT SOURCED: stock value of one room; research.md 5c found no published "
                "food-loss figure; assumes the alert lets the owner save the whole stock")


def twin_daily_kWh(scenario: str, s: ImpactScenarioParams = IMPACT_SCENARIOS) -> float:
    """Mean electrical energy per day (kWh/day, compressor + defrost heater) of the v2 twin.

    Mean of ``s.twin_runs`` runs of ``s.twin_hours``; faults are active from the first step.
    """
    onset = None if scenario == "normal" else 0.0
    frames = twin_v2.simulate_batch(scenario, s.twin_runs, hours=s.twin_hours, onset_h=onset,
                                    seed=s.twin_seed)
    per_run = [f.P_el_W.sum() * ROOM.dt / 3.6e6 * 24.0 / s.twin_hours for f in frames]
    return float(sum(per_run) / len(per_run))


def _row(scenario: str, quantity: str, value: float, unit: str, formula: str, source: str) -> dict:
    """One row of the impact table."""
    return dict(scenario=scenario, quantity=quantity, value=float(value), unit=unit,
                formula=formula, source=source)


def _energy(a: ImpactAssumptions, s: ImpactScenarioParams) -> dict[str, tuple[float, list[dict]]]:
    """Scenario -> (kWh saved per year, rows explaining how)."""
    use = a.unit_power_kW * a.duty * a.hours_per_year
    poster = [
        _row(POSTER, "energy use", use, "kWh/year", "unit_power_kW x duty x hours_per_year",
             "ASSUMPTION: Phase 1 poster (3 kW unit, duty 0.60); 8760 h/year"),
        _row(POSTER, "energy saved", use * a.saving_fraction, "kWh/year", "energy use x saving_fraction",
             "ASSUMPTION: Phase 1 poster (10 % saved by early fault detection)"),
    ]
    normal, fouled = twin_daily_kWh("normal", s), twin_daily_kWh("fouled_condenser", s)
    days = max(s.fouled_unnoticed_days - s.detect_delay_days, 0.0)
    twin_src = (f"v2 twin (coldroom.twin_v2), mean of {s.twin_runs} runs of {s.twin_hours:.0f} h, "
                f"seed {s.twin_seed}; Tunis August ambient")
    twin = [
        _row(TWIN, "energy use, normal", normal, "kWh/day", "sum(P_el_W x dt) per day", twin_src),
        _row(TWIN, "energy use, fouled condenser", fouled, "kWh/day",
             "sum(P_el_W x dt) per day, fault active from t = 0", twin_src),
        _row(TWIN, "fouling penalty", fouled - normal, "kWh/day", "fouled - normal", twin_src),
        _row(TWIN, "energy saved", (fouled - normal) * days, "kWh/year",
             "fouling penalty x (fouled_unnoticed_days - detect_delay_days)",
             f"ASSUMPTION: fouling unnoticed {s.fouled_unnoticed_days:.0f} days/year without the "
             f"monitor, cleaned {s.detect_delay_days:.0f} day after onset with it (not sourced)"),
    ]
    return {POSTER: (use * a.saving_fraction, poster), TWIN: ((fouled - normal) * days, twin)}


def _payback_months(kwh_saved: float, tariff: float, a: ImpactAssumptions,
                    s: ImpactScenarioParams) -> float:
    """device_cost / monthly TND saving (inf when nothing is saved)."""
    monthly = kwh_saved * tariff / s.months_per_year
    return a.device_cost_TND / monthly if monthly > 0 else float("inf")


def annual_impact(a: ImpactAssumptions = IMPACT, s: ImpactScenarioParams = IMPACT_SCENARIOS) -> pd.DataFrame:
    """Impact table (scenario, quantity, value, unit, formula, source) for both scenarios."""
    rows = []
    for scenario, (kwh, energy_rows) in _energy(a, s).items():
        tnd = kwh * a.tariff_TND_per_kWh
        rows += energy_rows + [
            _row(scenario, "cost saved", tnd, "TND/year", "energy saved x tariff_TND_per_kWh", _SRC_TARIFF),
            _row(scenario, "CO2 avoided", kwh * a.co2_kg_per_kWh, "kg CO2/year",
                 "energy saved x co2_kg_per_kWh", _SRC_CO2),
            _row(scenario, "payback", _payback_months(kwh, a.tariff_TND_per_kWh, a, s), "months",
                 "device_cost_TND / (cost saved / 12)", _SRC_DEVICE + "; " + _SRC_TARIFF),
            _row(scenario, "product loss avoided per cut", s.product_value_TND, "TND/cut",
                 "product_value_TND", _SRC_PRODUCT),
        ]
    return pd.DataFrame(rows, columns=COLUMNS)


def sensitivity(a: ImpactAssumptions = IMPACT, s: ImpactScenarioParams = IMPACT_SCENARIOS) -> pd.DataFrame:
    """Low / high cost saving, payback and CO2 for the tariff and CO2-factor alternatives."""
    lo_t, hi_t = a.tariff_low_TND_per_kWh, a.tariff_TND_per_kWh
    lo_c, hi_c = sorted((s.co2_alt_kg_per_kWh, a.co2_kg_per_kWh))
    rows = []
    for scenario, (kwh, _) in _energy(a, s).items():
        rows += [
            dict(scenario=scenario, quantity="cost saved", low=kwh * lo_t, high=kwh * hi_t, unit="TND/year",
                 basis=f"tariff {lo_t} / {hi_t} TND/kWh (research.md 5a, [26],[27])"),
            dict(scenario=scenario, quantity="payback", low=_payback_months(kwh, hi_t, a, s),
                 high=_payback_months(kwh, lo_t, a, s), unit="months",
                 basis=f"tariff {hi_t} / {lo_t} TND/kWh (research.md 5a, [26],[27])"),
            dict(scenario=scenario, quantity="CO2 avoided", low=kwh * lo_c, high=kwh * hi_c,
                 unit="kg CO2/year",
                 basis=f"{lo_c} kg/kWh (IFI 2019, [29]) / {hi_c} kg/kWh (IEA 2023, [30])"),
        ]
    return pd.DataFrame(rows, columns=["scenario", "quantity", "low", "high", "unit", "basis"])
