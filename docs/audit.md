# Audit of the team inputs

Date of audit: 29 November 2026. Scope: everything the four groups handed over (folder `_incoming/`).
The Group 2 scripts were read line by line and run. Verbatim copies are kept in `tests/legacy/` and
cited below as `file:line`. Their outputs are frozen in `tests/reference/` (rebuilt by
`python scripts/make_reference.py`).

Names of the copies in `tests/legacy/`:

| Original file | Copy |
|---|---|
| `cold_room_normaloperation.py` | `normaloperation.py` |
| `step2.py` | `step2.py` |
| `step3.py` | `step3.py` |
| `cold_room_detection (1).py` | `detection.py` |
| `cold_room_safetime.py` | `safetime.py` |

## 1. Inventory

### Group 2: digital twin and analysis (`_incoming/g2_twin/`)

| File | Lines | Purpose | Inputs | Outputs |
|---|---|---|---|---|
| `cold_room_normaloperation.py` (step 1) | 59 | 24 h simulation of one cold room with an on/off thermostat. Counts the ON and OFF runs, compares them with the closed-form solution, draws one plot. | None. Constants in the file. | Printed statistics, one figure. Runs at import (see bug B1). |
| `step2.py` (step 2) | 207 | Five 48 h scenarios: normal, fouled condenser, refrigerant leak, door left open, power cut. Fault starts at hour 12. | None. Constants in the file. | One CSV per scenario and `step2_summary.csv` in `data/processed/`, two PNG figures. |
| `step3.py` (step 3) | 178 | The same power cut (4 h at hour 12) with no ice, 3 kg and 6 kg of ice. Ice is an enthalpy node that melts during the cut and is refrozen by the evaporator. | None. | `power_cut_{no_pcm,pcm_3kg,pcm_6kg}.csv` and `step3_summary.csv` in `data/processed/`, one PNG. |
| `cold_room_detection (1).py` (step 4) | 713 | Fault detection. Learns a "normal" profile from cycle statistics (median and MAD), applies rules for the four faults, adds an Isolation Forest. Reads any CSV in a common format. Command line plus `--selftest`. | CSV files of normal, fault and held-out normal runs. With no arguments it generates demo CSVs with its own built-in simulator. | `detection_summary.csv`, `normal_profile.csv`, per-fault cycle tables, one PNG. |
| `cold_room_safetime.py` (step 5) | 719 | Safe time during a power cut: M1 linear extrapolation, M2 physical model with tau learned from history and an assumed ice conductance, M3 same model with the ice conductance fitted on the first minutes, Mc = min(M2, M3). Command line plus `--selftest`. | A history CSV (room without ice) and one CSV per cut. With no arguments it simulates its own cases and runs a sweep over cut start times. | `safe_time_results.csv`, `safe_time_sweep.csv`, `safe_time_sweep_summary.csv`, two PNG. |

Only the step 4 and step 5 scripts have tests (the two `--selftest` modes). Steps 1 to 3 have none.

### Group 1: firmware (`_incoming/g1_firmware/`)

| File | Purpose |
|---|---|
| `SOURCE.md` | Notes on the Wokwi project (id 481942461544158209, "task1"). The sketch itself is not in the folder: only these notes are. Everything in section 2 about the firmware comes from `SOURCE.md` and has not been checked against `sketch.ino`. |

What `SOURCE.md` says: three DS18B20 probes on GPIO4 read in index order; door contact on GPIO15;
mains sense on GPIO16; a potentiometer on GPIO34 standing in for compressor current (0 to 5 A); events
`power_cut`, `power_back`, `door_open`, `door_alarm` (after 2 min) and `no_cooling` (room above setpoint
4 + 2 C for 10 min, mains on, compressor off); one CSV line on the serial port every 10 s; no WiFi and no
MQTT. `diagram.json` and `libraries.txt` could not be retrieved from the public page.

### Group 3: literature data (`_incoming/g3_literature/`)

| File | Purpose |
|---|---|
| `Groupe3_dataset_complet_2.csv` | 5 985 rows by 26 columns of measurements and parameters collected from papers and public datasets, with the source, the status of each row (measured, digitised from a figure, model, ...) and the original reference. Profile in section 6. |

### Group 4: dashboard

Not received. Group 4 is still working on it (see section 5).

### Documents (`_incoming/docs_src/`)

| File | What it is (from its first page) |
|---|---|
| `cold_room_brief (1).pdf` | Project idea, October 2026: problem, solution, fault table. |
| `IAS CHALLENGE — TSYP14.pdf` | The challenge text. |
| `IAS-TSYP-CHALLENGE-POSTER.pdf` | The Phase 1 poster. |
| `01_Hardware_ESP32_Simulation.pdf` | Group 1 work brief (box, firmware, Wi-Fi and MQTT). |
| `02_Digital_Twin_Data_Analysis.pdf` | Group 2 work brief. |
| `03_Scientific_Data_Collection.pdf` | Group 3 work brief (literature data). |
| `03_RealWorld_Testing_PCM.pdf` | Group 3 work brief (home-fridge experiments with ice). |
| `04_Dashboard_Telegram_Alerts.pdf` | Group 4 work brief (dashboard and Telegram). |

## 2. Parameter conflicts

The scripts do not describe one room. Steps 1 to 3 share one set of constants, and steps 4 and 5 each carry
their own simulator with different constants. Every value below was read from the code.

| Item | Steps 1 to 3 (twin) | Step 4 detection simulator | Step 5 safe-time simulator |
|---|---|---|---|
| Cooling power Qc | 700 W (`step2.py:19`, `step3.py:22`) | Cooling term `4e-3 * eff` K/s while ON, `eff` = 0.78 for fouled condenser and refrigerant leak (`detection.py:575`, `:585`). Equal to 1 600 W only if C = 400 kJ/K, which that script does not state. | 800 W (`safetime.py:405`) |
| Heat gain from outside | UA = 15 W/K, C = 400 kJ/K, tau = C/UA = 7.41 h (`step2.py:19`) | Coefficient `8e-5` per second, tau = 3.47 h (`detection.py:585`) | UA = 15, C = 400 kJ/K, tau = 7.41 h (`safetime.py:405`) |
| Thermostat | Set point 3 C, band 1 C, so 2 to 4 C, no minimum run time (`step2.py:20`, `:70`) | ON above 4.5 C, OFF below 3.5 C, at least 180 s between switches (`detection.py:581-584`) | Same as step 4 (`safetime.py:426-429`) |
| Outside temperature | 25 C constant (`step2.py:20`) | 25 + 1.5 sin(day) (`detection.py:573`) | 25 + 1.0 sin(day) (`safetime.py:422`) |
| Compressor current ON | 1.2 A (`step2.py:24`) | 4.0 A, 3.4 A in the leak scenario (`detection.py:587`) | 4.0 A (+0.02 offset) (`safetime.py:442`) |
| Ice (PCM) to room conductance | 10 W/K per kg (`step3.py:41`) | not modelled | 20/3 = 6.67 W/K per kg (`safetime.py:48`, `:409`) |
| Ice refreezing | Through the evaporator, 40/3 W/K per kg, takes cooling power from the room (`step3.py:42`, `:83`) | not modelled | Instant and complete as soon as the power is on (`safetime.py:437-438`) |
| Safety limit | 4 C (dairy), 8 C as a second threshold (`step2.py:21`, `step3.py:24`, `:36`) | not used | 8 C (`safetime.py:45`) |
| Start temperature | Set point, 3 C | 8 C, compressor ON (`detection.py:569`) | 4 C, compressor OFF (`safetime.py:416`) |
| Mains column in the CSV | absent | absent | `power_ok` (`safetime.py:443`; aliases `mains_ok`, `grid_ok` at `:69`) |
| Ambient column in the CSV | `T_out` | `T_amb` | `T_out` |

Consequence: today the detection results (step 4) and the safe-time results (step 5) describe other rooms than
the one in the step 3 figure. The plan is to rerun steps 4 and 5 on data from one single twin. That changes their
headline numbers on purpose. The original numbers stay frozen in `tests/reference/`, and the new library must
reproduce them when it is given the same input data. Each changed number will be listed in `docs/changes.md`.

## 3. Duplicated logic

| What | Where | Note |
|---|---|---|
| CSV loader (time column in seconds, minutes, hours or timestamps; column aliases; state parsing; debounce; gap splitting) | `detection.py:93-193` and `safetime.py:76-165` | `_find`, `_to_time`, `_parse_state`, `_debounce` and `TIME_ALIASES` are the same code in both files, apart from one comment. The two `load_csv` functions differ in the columns they keep, and the alias lists differ (bug B5). |
| Debounce of the compressor signal | `detection.py:123-136` and `safetime.py:106-118` | Identical. |
| Thermostat | `normaloperation.py:10-11`, `step2.py:70-73`, `step3.py:75-78`, `detection.py:580-584`, `safetime.py:425-429` | Two different thermostats (2 to 4 C without minimum run time; 3.5 to 4.5 C with 180 s). |
| Room simulator | `step2.py:45`, `step3.py:57`, `detection.py:566`, `safetime.py:409` | Four simulators. Steps 2 and 3 share constants. Steps 4 and 5 each use their own (section 2). |
| Constants `dt`, `C`, `UA`, `Qc`, `T_out`, `T_set`, `band` | `normaloperation.py:4-6`, `step2.py:18-20`, `step3.py:21-23` | Copied, not imported. |
| Run-length encoding of the ON/OFF signal | `normaloperation.py:20`, `step2.py:104-115`, `detection.py:208-224`, `safetime.py:169-170` | Four versions, each tied to its own file. |

## 4. Bugs and weak points

Each item was checked by reading the code and, where stated, by running it.

| ID | Where | Finding | Effect |
|---|---|---|---|
| B1 | `normaloperation.py:9-60` | No `if __name__ == "__main__"` guard. The 24 h simulation, the printing and `plt.show()` run as soon as the file is imported. Checked by running it with `runpy`. | Cannot be reused as a module. Reference script runs it with `runpy` and parses the printed text. |
| B2 | `step2.py:10-11`, `step3.py:13-14`, `step3.py:132`, `detection.py:6-10`, `safetime.py:20-23` | Docstrings name files that do not exist: `step2_faults_events.py`, `step3_pcm.py`, `cold_room_detection.py`, `safetime.py`. The files were delivered as `step2.py`, `step3.py`, `cold_room_detection (1).py`, `cold_room_safetime.py`. | The documented `from step3_pcm import simulate_pcm` fails. Cosmetic, but it misleads. |
| B3 | `safetime.py:437-438` | In the step 5 simulator the ice is reset to fully frozen the moment the power is on (`Tp, frac = 0.0, 0.0`). It also exchanges no heat with the room outside a cut. Step 3 models refreezing through the evaporator, which takes time and cooling power. | Step 5 starts every cut with full ice. It does not cover a second cut soon after the first. |
| B4 | table in section 2 | Steps 4 and 5 simulate different rooms from steps 1 to 3 and from each other. | The three results cannot be combined in one story without rerunning them on one twin. |
| B5 | `detection.py:75` | The ambient aliases are `T_amb`, `T_ambient`, `Tamb`, `T_ext`, `T_outdoor`, `ambient`. The twin writes its ambient as `T_out`. Checked: loading `step2/normal.csv.gz` with the step 4 loader gives a `T_amb` column that is entirely missing, so ambient compensation is silently off. `safetime.py:66` does accept `T_out`. | Step 4 on the twin's own CSV loses the ambient correction without any warning. |
| B6 | `step2.py:117-121` | `summarize` splits cycles by their start time (`start_s < onset`). The cycle that starts at 11.87 h is still running when the fault starts at 12 h, so it counts as "before" although it contains the fault. Checked: the first 12 h are identical in all five scenarios, yet `ON_before_min` is 36.2 (normal), 37.33 (fouled), 36.22 (leak), 39.37 (door), 33.38 (power cut) in `step2_summary.csv`. | The "before" columns of the step 2 table are not clean reference values. |
| B7 | `step2.py:20-21` | The safety limit T_lim = 4 C is the same as the thermostat's upper switch point (T_set + band = 4 C). A cut that starts late in an ON phase crosses 4 C within minutes. In `step3_summary.csv` the no-ice case has T_start_cut 3.55 C and a safe time of 9.5 min. The authors say so in `step3.py:170-172` and handle it in step 5 with a sweep over start times and a limit of 8 C. | The step 3 safe times (9.5, 56.33, 69.5 min) depend on the thermostat phase at the start of the cut. They are not a property of the room. |
| B8 | `SOURCE.md` | Firmware reads the three DS18B20 probes by index, so the room, evaporator and condenser roles depend on wiring order. No WiFi or MQTT, serial CSV only. Not verified against the sketch (not in the folder). | The Group 1 brief asks for MQTT (step 4 of that brief), so the data path to the dashboard does not exist yet. |
| B9 | `safetime.py:501` | The sweep seed is `1000 + offset + int(10 * m)`. 16 seed values are used by more than one (offset, case) pair, for example offset 0 with 3 kg and offset 30 with no ice both use 1030. Checked by listing the seeds. | Noise is repeated across some sweep cases. The statistics are slightly less independent than they look. Small effect. |
| B10 | `detection.py` run on its demo, see `tests/reference/step4/detection_summary.csv` | Observed behaviour, not a code error: the fouled-condenser and refrigerant-leak runs also raise `door_open` (column `other_rules_after`), and the Isolation Forest does not detect the door and power-cut runs (`iforest_detected` False). | Rules overlap between faults, and the Isolation Forest adds nothing for these two faults on this data. |
| B11 | `safetime.py:641-645` | The self-test "M3 beats M2 when the ice conductance is 30 % off" compares the mean over the 3 kg and 6 kg cases. From the self-test log: M3 sweep MAE is [9.2, 12.2] and M2 is [17.4, 10.3] min, so M3 is worse than M2 for 6 kg. | The claim that M3 is better holds on average, not in each case. |
| B12 | `step2.py:185`, `step3.py:165`, `safetime.py:606` | CSVs are written with `float_format="%.3f"` (the summary tables are rounded to 2 decimals). | Regression comparisons must use a tolerance of at least 5e-4. |

## 5. Missing items

| Item | Status |
|---|---|
| Dashboard and Telegram alerts (Group 4) | Not received. The work brief exists (`04_Dashboard_Telegram_Alerts.pdf`). |
| MQTT and Wi-Fi in the firmware | Absent from the sketch notes. The Group 1 brief lists it as step 4. |
| `diagram.json` and `libraries.txt` of the Wokwi project | Could not be retrieved from the public page. The user has to export them. |
| Iced evaporator fault | In the project brief fault table (`cold_room_brief (1).pdf`, "Iced evaporator: weak cooling while the compressor runs, start a defrost"). Not simulated: step 2 has five scenarios (`step2.py:40-41`) and step 4 knows four faults (`detection.py:46`). |
| Calibration against the Group 3 dataset | No script reads `Groupe3_dataset_complet_2.csv`. The twin constants are assumptions marked as such in the code (`step3.py:41-42`). |
| One shared parameter set and one shared CSV format | Does not exist (sections 2 and 3). |
| Tests for steps 1 to 3 | None. |
| A requirements file or package layout | None. Scripts are standalone files. |

## 6. Group 3 dataset profile

Computed with pandas from `Groupe3_dataset_complet_2.csv` (read as UTF-8 with a byte-order mark).

* 5 985 rows, 26 columns, no duplicated rows or record ids.
* Rows by data type:

| Type | Meaning in the file | Rows |
|---|---|---|
| A | Normal operation | 1 839 |
| B | Power-cut warming (no PCM) | 994 |
| C | PCM effect | 3 045 |
| D | Faults | 42 |
| E | Typical parameters | 65 |

* 26 distinct sources. One source, Kiran-Yildirim 2022 (a 72 L lab cabinet at 20 C), supplies 4 536 rows, which
  is 75.8 % of the file. Next: Gin, Farid and Bansal 2010 (153 L freezer), 900 rows; Arun et al. 2024
  (3.4 m3 micro cold room), 207 rows; Mane and Patil 2025, 143 rows.
* 19 digitised curves (rows with a `curve_id`: 5 675 rows, 5 % of rows have none). By type: A has 3 curves, B has 5,
  C has 11. Curve lengths run from 134 to 1 093 points. Only one curve comes from something close to a cold
  room: `ARUN24-F11-noload` (191 rows, type A). The other 18 are cabinets, a domestic fridge or a freezer.
* Types D and E have no curves. Type D (faults) is 42 rows of single values, for example the power change needed to
  detect a fault at 95, 99 and 99.9 % confidence.
* Status of the rows: digitised 5 231; digitised from a model 444; published measured 238; standard test method 14;
  calculated by the group 11; published model input 11; dataset description 8; published unit doubtful 7;
  published model 6; published specification 6; guideline 6; protocol 3.
* Units: 5 242 rows in C, 488 in kW (compressor power), the rest in min, %, h and others. Time unit is minutes
  for 4 782 rows, hours for 893, empty for 310. `value` is empty in 51 rows. `value_min`, `value_max` and `value_text`
  are almost always empty.
* Ambient temperature, where given: 15.6 to 37.8 C, median 20 C.
* PCM: 2 934 rows have no PCM. The others are mostly water ice (1 384 + 12 rows) and a sodium sulphate solution
  that melts at -1.2 C (1 097 + 24 rows), plus a eutectic that melts at -15 C (493 rows).

What this means for the project: the data supports a comparison of shapes (cycle length, warming curves, effect
of ice) on small cabinets. It does not contain a walk-in cold room with a power cut, and only one of its 19 curves comes from a cold room, so it cannot calibrate a walk-in room on its own.

## 7. Frozen reference outputs

`python scripts/make_reference.py` runs the unchanged legacy code and writes `tests/reference/` (17 files, about
1.6 MB). Running it twice gives identical files.

| File | From | Content |
|---|---|---|
| `normal_stats.json` | step 1, printed values | ON 36.2 min, OFF 40.6 min, period 76.8 min, duty 0.471; theory ON 36.1, OFF 40.4, duty 0.471. |
| `step2/*.csv.gz`, `step2_summary.csv` | step 2 | Five scenario CSVs and the summary table. |
| `step3/*.csv.gz`, `step3_summary.csv` | step 3 | Three power-cut CSVs and the summary table. |
| `step4/detection_summary.csv`, `normal_profile.csv`, `holdout.json` | step 4 on its own demo inputs | Four faults detected by the rules; 806 held-out cycles, 0 false rule episodes, 0 false Isolation Forest episodes, `duty_rel` calibrated to 0.10. |
| `step5/safe_time_results.csv`, `safe_time_sweep_summary.csv`, `tau.json` | step 5 on its own demo, with sweep | tau 7.40 h from the past cut (7.44 h from cycles), results for no ice, 3 kg, 6 kg. |

The step 4 and 5 inputs are not stored. The legacy simulators regenerate them at test time (the step 4 script
falls back on its built-in simulator because `cold_room_scenarios` is not on the path).

## 8. Self-tests of the original scripts

Both were run unchanged from a temporary working folder with `MPLBACKEND=Agg`:

```
python tests/legacy/detection.py --selftest --out <temp dir>
python tests/legacy/safetime.py  --selftest --out <temp dir>
```

| Script | Result | Checks |
|---|---|---|
| `detection.py --selftest` | PASS (exit code 0, "SELFTEST PASSED") | 12 of 12: four faults detected with full columns and with minimal columns, no rule alarm on held-out normal data (twice), trailing power cut detected, 2 h logging gap raises no alarm. |
| `safetime.py --selftest` | PASS (exit code 0, "SELFTEST PASSED") | 13 of 13: tau from cycles within 10 % and from a past cut within 5 % of the true value, M2 error on no ice -1.3 min, M3 within 10 % for 3 kg and 6 kg, M1 on the conservative side, M3 better than M2 when the ice conductance is 30 % off (on average, see B11), automatic cut start, column aliases, cut shorter than the safe time reported as censored. |

No failing lines.
