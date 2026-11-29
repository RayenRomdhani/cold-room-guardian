# Literature data (bench-scale and room-scale validation)

| File | Content |
|---|---|
| `groupe3_dataset.csv` | Verbatim copy of Group 3's literature extraction (`Groupe3_dataset_complet_2.csv`, 5985 records, UTF-8 with BOM). Never edited. |
| `curves/<curve_id>.csv` | One digitised curve per file, columns `time_h, value, unit` (time converted from the source unit, values unchanged). |
| `data_catalogue.csv` | One row per curve: source, reference, link, equipment, volume, ambient, case, PCM, where in the source, status, number of points, file. |
| `ref_map.csv` | Merged reference list: `final_ref` (the single IEEE numbering of the report), `source_short`, `year`, `full_citation_ieee`, `group3_ref`, `research_ref`, `link`. |
| `walkin_ranges.csv` | Published walk-in / cold-room values used by `coldroom.validation.room_checks`, each with its reference, place in the source and link. Rows the literature search did not find stay `not found`. |

`curves/` and `data_catalogue.csv` are regenerated from `groupe3_dataset.csv` with
`python -m coldroom.validation`.

## References: one merged numbering (`ref_map.csv`)

Two source numberings exist and collide (`[1]` is Kiran-Yildirim 2022 in Group 3's dataset
but the IIR walk-in guide in the project evidence file `.work/research.md`). Report text uses
only `final_ref`:

- `[1]`-`[42]`: the research.md references, numbers unchanged, citations copied verbatim
  (`research_ref` = `final_ref`).
- `[43]`-`[63]`: the Group 3 sources not already in research.md, in Group 3's order. Group 3
  gives only a short name and a link, so `full_citation_ieee` is left empty for them (no field
  is invented); `year` is the year printed in Group 3's short name, empty if none.
- Five Group 3 sources are the same document as a research.md reference (same DOI or
  document) and share its number: Group 3 `[4]` Arun 2024 = `[4]`, `[11]` Oro 2012 = `[16]`,
  `[18]` Cleland 2015 = `[9]`, `[19]` Evans 2014 (Energy and Buildings) = `[7]`, `[21]` WICR test
  method v3 = `[2]`.
- `ref_ieee` (Group 3 numbering) is kept in the dataset copy, the catalogue and the bench table;
  `ref` (research.md numbering) is kept in `walkin_ranges.csv`; both also carry `final_ref`.
  `python -m coldroom.validation` prints sources as "source_short year [final_ref]".

## Inspection of the 19 curves

Data types in the dataset: A normal operation, B power-cut warming without PCM, C PCM effect,
D faults, E typical parameters. Only A, B and C records carry a `curve_id`; every curve has a
single `quantity`, `unit`, `case`, `ambient_C`, `link` and `where_in_source`, and its time
column is sorted with no duplicate times.

| curve_id | type | quantity | time unit | points | ambient (°C) | case | status | fitted? |
|---|---|---|---|---|---|---|---|---|
| ARUN24-F11-noload | A | cold room air temperature (°C) | min | 191 | not given | no-load pull-down then thermostat cycling | digitised | no: type A (normal operation), compressor running |
| KY22-F2-noPCM | A | cabinet air temperature (°C) | min | 1093 | 20 | no PCM, 2 h running window | digitised | no: type A, thermostat cycling |
| KY22-power-noPCM | A | compressor power (kW) | min | 478 | 20 | no PCM | digitised | no: type A, power not temperature |
| GIN10-F5-CFD-noPCM | B | cabinet air temperature (°C) | h | 200 | 19 | CFD model, no PCM | digitised_model | yes, first order (model curve, not a measurement) |
| GIN10-F5-exp-noPCM | B | cabinet air temperature (°C) | h | 200 | 19 | experimental, no PCM | digitised | yes, first order |
| KY22-F6a-no_PCM | B | cabinet air temperature (°C) | min | 177 | 20 | no PCM | digitised | yes, first order |
| KY22-F6b-no_PCM | B | cabinet air temperature (°C) | min | 272 | 20 | no PCM | digitised | yes, first order |
| MP25-F2-noPCM | B | stored water temperature (°C) | min | 134 | 32 | 6 h compressor ON, then power off at 360 min | digitised | yes, first order on the warming part only (from the minimum, 362 min, onward) |
| GIN10-F6-CFD-PCM | C | cabinet air temperature (°C) | h | 244 | 19 | CFD model, PCM panels (eutectic, -15 °C, 285 kJ/kg) | digitised_model | first order only; PCM model not fitted (PCM amount "not reported") |
| GIN10-F6-exp-PCM | C | cabinet air temperature (°C) | h | 249 | 19 | experimental, PCM panels (same eutectic) | digitised | first order only; PCM amount "not reported" |
| KY22-F2-water_600mL | C | cabinet air temperature (°C) | min | 642 | 20 | water 600 mL, 2 h running window | digitised | no: thermostat cycling, not a warming curve |
| KY22-F6a-water_400_mL | C | cabinet air temperature (°C) | min | 176 | 20 | water 400 mL (0 °C, 333 kJ/kg) | digitised | yes, first order and PCM model |
| KY22-F6a-water_600_mL | C | cabinet air temperature (°C) | min | 179 | 20 | water 600 mL | digitised | yes, first order and PCM model |
| KY22-F6a-water_800_mL | C | cabinet air temperature (°C) | min | 179 | 20 | water 800 mL | digitised | yes, first order and PCM model |
| KY22-F7a-warming | C | cabinet air temperature (°C) | min | 175 | 20 | water 600 mL, power failure period | digitised | yes, first order and PCM model |
| KY22-F6b-Na2SO4_1.0wt | C | cabinet air temperature (°C) | min | 270 | 20 | Na2SO4 1.0 wt%, 600 mL | digitised | first order only; latent heat of the solution not given in the dataset |
| KY22-F6b-Na2SO4_2.0wt | C | cabinet air temperature (°C) | min | 270 | 20 | Na2SO4 2.0 wt%, 600 mL | digitised | first order only; latent heat not given |
| KY22-F6b-Na2SO4_4.0wt | C | cabinet air temperature (°C) | min | 273 | 20 | Na2SO4 4.0 wt%, 600 mL | digitised | first order only; latent heat not given |
| KY22-F7b-warming | C | cabinet air temperature (°C) | min | 273 | 20 | Na2SO4 1.0 wt%, power failure period | digitised | first order only; latent heat not given |

Summary: 3 type A curves (not fitted), 5 type B curves (all fitted), 11 type C curves
(10 warming curves fitted with the first-order model, 4 of them also with the PCM model;
`KY22-F2-water_600mL` is a thermostat-cycling record and is not fitted).

## Assumptions of the bench-scale fits (also stated in `coldroom.validation`)

- Warming segment = from the minimum of the curve to its end; time is reset to 0 at that
  minimum. This removes the 6 h pull-down that precedes the power-off in `MP25-F2-noPCM`.
- A curve counts as a warming curve when, after its minimum, it never falls more than
  1.0 °C below its running maximum (digitisation noise tolerance). Thermostat cycling fails
  this test.
- First-order model `T = T_inf - (T_inf - T0) exp(-t/tau)` with `T_inf` fixed to the reported
  ambient temperature.
- PCM model = the safe-time forward model (`coldroom.safetime.forward_time`): one air node
  (capacity C, conductance UA = C/tau to ambient) plus a PCM node at its melting point that
  melts and then warms as water. The PCM is assumed fully frozen at its melting point at
  t = 0. Water mass from volume at 1 kg/L; melting point and latent heat taken from the
  `pcm_type` text of the dataset. Fitted: tau, C, hp (air-PCM conductance), T0.
- Digitised points are treated as exact; the RMSE therefore includes digitisation error.

## Room-scale verdicts (`coldroom.validation.room_checks`)

`within` / `below` / `above` for a published range; `meets` / `exceeds` for a maximum limit;
`not found` when the literature search found no value; `not modelled` when the twin has no
counterpart. ASSUMPTION: a single published value (low = high) has no spread, so the twin is
`comparable` when within ±20 % of it (`POINT_TOL`), otherwise `below` / `above`.
