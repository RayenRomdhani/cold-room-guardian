# Literature data (bench-scale and room-scale validation)

| File | Content |
|---|---|
| `groupe3_dataset.csv` | Verbatim copy of Group 3's literature extraction (`Groupe3_dataset_complet_2.csv`, 5985 records, UTF-8 with BOM). Never edited. |
| `curves/<curve_id>.csv` | One digitised curve per file, columns `time_h, value, unit` (time converted from the source unit, values unchanged). |
| `data_catalogue.csv` | One row per curve: source, reference, link, equipment, volume, ambient, case, PCM, where in the source, status, number of points, file. |
| `walkin_ranges.csv` | Published walk-in / cold-room values used by `coldroom.validation.room_checks`, each with its reference, place in the source and link. Rows the literature search did not find stay `not found`. |

`curves/` and `data_catalogue.csv` are regenerated from `groupe3_dataset.csv` with
`python -m coldroom.validation`.

## Two reference lists

- `ref_ieee` in `groupe3_dataset.csv`, `data_catalogue.csv` and the bench-validation table is
  Group 3's own numbering (for example `[1]` = Kiran-Yildirim 2022, `[7]` = Gin, Farid & Bansal 2010).
- `ref` in `walkin_ranges.csv` is the numbering of the project's evidence file
  (`.work/research.md`, for example `[1]` = IIR / Efficiency for Access walk-in guide 2023).
  Every row also carries a short source name and its open-access link, so it can be read
  without that file.

## Step 1: inspection of the 19 curves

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
