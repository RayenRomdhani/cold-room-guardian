# Cold-Room Guardian: Predictive Maintenance and Power-Cut Resilience for Walk-in Cold Rooms in Tunisian Food SMEs

Formatted version with figures: [report.pdf](report.pdf)

::: kicker
TSYP14 IEEE IAS Technical Challenge · Phase 2 technical report
:::

::: authors
Team 7ARA YAGHORT · TSYP14 IEEE IAS Technical Challenge
:::

::: subtitle
Focus area: Resilient Industrial Systems · December 2026
:::

::: abstract
**Abstract.** Cold-Room Guardian is a clamp-on ESP32 monitor for walk-in cold rooms. It detects compressor faults, forecasts how long the food stays safe during a power cut, models an ice (PCM) buffer, staggers the compressor restart, keeps a digital HACCP log and sends dashboard and Telegram alerts. We found no other retrofit that reports a food safe-time forecast with a tested error band. The proof of concept is simulation only: a digital twin of a small walk-in room in a Tunis August climate, the firmware in Wokwi and a hand-calculated front-end. On the twin, a fouled condenser, an open door and a power cut are each detected in 40/40 runs. A refrigerant leak is found within 36 h in 19/20 runs when it starts at noon and in 0/20 when it starts at midnight. No false alarm occurred in 70 fresh normal days (95 % upper bound 0.30 per 7 days). The food forecast is optimistic by 1.6-5.6 min on average, its band covers 11/16 cuts with 6 kg of ice against a 0.90 target, and 6 kg of ice adds 81 min of safe time.
:::

::: contributions
- A food safe-time forecast for a retrofit room: a two-node air/product model that learns the room from its own OFF phases and reports the lower end of an error band with tested coverage.
- Compressor fault rules that need no access to the refrigerant circuit, built on cycle features from clamp-on sensors, with detection and false-alarm rates measured on 160 seeded runs and 70 fresh normal days.
- Ice-buffer sizing and a staggered restart, which add safe time per kg of ice and lower the restart peak when the mains return.
- An audited, reproducible twin: 12 issues fixed in the team's original scripts and a two-scale check against published data.
Sections 1-8 follow the eight steps of the challenge methodology, one step per section; Section 9 states the limits.
:::

## 1. Industrial problem

Tunisian food SMEs (dairies, pastry workshops, fish and meat processors) store their products in walk-in cold rooms. In summer 2026 STEG ran nationwide, unannounced rotating cuts and asked customers to reduce use between 13:00 and 17:00, when demand was about 30 % above normal [32]. One economist put the direct losses of the cuts above 50 million TND [33], and the restaurateurs' chamber reported that about 70 % of restaurants were affected [34]. We found no published figure for food lost in cold rooms, so we claim none. Record keeping is also a legal duty: Tunisian meat establishments must run automatic temperature recorders in frozen-storage rooms above 10 m³ and keep the records for a year [73], yet the project brief observes paper logs in practice.

During a cut nobody knows how long the food stays safe, so staff open the door to check, which warms the room, or they discard stock. In normal running, a fouled condenser or a refrigerant leak raises the energy use and stays hidden until the compressor fails. The scope is one chilled room (set point 3 °C, band 2-4 °C) with its existing condensing unit, which is not modified.

## 2. Process mapping (AS-IS)

The Phase 1 poster mapped the current process across operation, maintenance and grid outage (Fig. 1, top; Table 1). A person reads a thermometer two or three times a day and fills a paper HACCP log. The compressor runs on its thermostat and nothing is recorded. Repairs follow failures, and after a cut every compressor restarts at once.

::: table
Table 1. AS-IS elements.
widths: 2.8, 14.2
| Element | Today |
|---|---|
| Information flows | thermometer → paper log 2-3 times a day → inspector; failure → phone call → technician; STEG cut → no information |
| Resources | operator, thermometer, paper log sheet, thermostat, existing condensing unit, external technician |
| Constraints | circuit and controller untouched (EN 378 [70]); budget about 150 TND; band 2-4 °C, food limit 8 °C; cuts unannounced, peak 13:00-17:00 [32]; records kept one year [73]; no refrigeration expertise on site |
| Bottlenecks | B1: no continuous data and no compressor data. B2: corrective-only maintenance hides faults and energy drift. B3: safe time unknown during a cut, so the door is opened to check and food is kept at risk or discarded. B4: simultaneous restart, with inrush and a demand peak when the grid is weakest. |
:::

## 3. Research and state of the art

*Scientific literature.* A practitioner's guide [1] describes walk-in rooms. Measured hold-over data are rare: a 3.4 m³ micro cold room with thermal storage [4], vaccine refrigerators that pass 8 °C 0.75-4.7 h after a power-off [5], and a non-peer-reviewed vendor value of 2 h for an empty walk-in [6]. Phase-change materials extend the hold-over of cabinets [17]; we found no peer-reviewed measurement on a chilled walk-in room with ice. Laboratory single-fault tests show that fouling and undercharge shift the condensing and evaporating temperatures, the capacity and the cycling, measured with circuit pressure sensors [18] that a retrofit cannot reach.

![AS-IS process (top) and the TO-BE process with Cold-Room Guardian (bottom).](results/fig1_asis_tobe.png){width=9.4cm}

*Standards and regulations.* EN 12830 [64] specifies temperature recorders for temperature-sensitive goods. The Codex hygiene principles [67] and ISO 22000 [68] make cold-storage temperature a monitored control point with records. In the EU, Regulation (EC) No 37/2005 [69] (as amended) requires recorders that comply with these standards for quick-frozen food, with records kept a year. In Tunisia, Art. 24 of the arrêté of 4 January 2013 [73] requires, in meat establishments, automatic recorders in every frozen-storage room above 10 m³, with dated records kept a year on paper or computer media. EN 378 [70] governs the refrigerating circuit, which the retrofit does not touch. We found no Tunisian (INNORPI) standard on cold-room temperature. The 8 °C headline limit meets the UK chill-holding rule [36] but is above the EU limit for fresh meat (7 °C) [35] and the US 5 °C rule [37], so 4 °C is kept as a sensitivity limit.

*Patents.* Each patent found covers one function: programmable restart delays [78], leak and dirty-condenser alarms from run time and circuit temperatures [80], charge level from compressor current plus a liquid-line probe [82], and PCM packs that keep a cabinet cold after a power failure [83]. The closest prior art [76] is a new battery-backed refrigerator that displays an estimated time before its compartment reaches a temperature where spoilage is likely; [77] computes a spoilage time (claims as shown in a third-party listing) but reports no accuracy. Cold-Room Guardian differs in four ways: (i) it is a clamp-on retrofit of an existing walk-in room, with no access to the circuit or controller; (ii) it forecasts the food (two-node air/product model), not the air; (iii) it learns the room time constant from its own OFF phases and uses a measured ambient and the ice mass; (iv) it reports a lower bound from an error band with tested coverage (15/16, 15/16, 11/16). Patents [76], [78], [80] and [83] have expired and [77] was abandoned; [82] is listed as active until 2030 (this is not a freedom-to-operate opinion).

*Industrial practice.* Cloud loggers [84], [88] record air temperature, alarm on thresholds and produce the HACCP record. Supervisory systems from controller makers [85], [87] add alarm management, HACCP reports and paid remote diagnostics, but assume the maker's controllers. None of the products checked publishes a food safe-time forecast during a cut or a staggered restart for a retrofit room.

We therefore found no low-cost retrofit that combines compressor fault detection, a tested food safe-time forecast, thermal buffering, a staggered restart and a digital HACCP log for SME cold rooms.

## 4. Solution exploration

We compared three system-level alternatives:

- A. Cloud logger plus manual procedures [84], [88]. It meets the recording duty of [69], [73] and can be certified to EN 12830 [64], but it does not see the compressor, gives no forecast during a cut, and its router also loses power during load shedding.
- B. Controller or BMS replacement [85], [87]. It is the most capable option (defrost and setpoint control, diagnostics, restart delay), but it replaces the room controller, needs a technician and has no public price.
- C. ESP32 retrofit guardian (this work): clamp-on sensing and a restart relay, with fault rules, food forecast, ice buffer, HACCP log and alerts.

Inside C, ice packs were preferred to a UPS, which must carry the compressor inrush and costs 5 to more than 20 times as much per kWh as thermal storage [1], and to a diesel genset (capex, fuel, emissions; complementary for critical sites). Rules on cycle features were preferred to fixed air thresholds, which react only once the air has warmed, and to a purely data-driven model, which needs labelled fault data that SMEs do not have; an Isolation Forest is kept as a second opinion.

## 5. Comparative analysis

The weights follow the SME's constraints (Table 2): cost 0.25 (the budget of a one-room SME), food-safety value 0.25 (B1, B3 and the legal record duty [73]), retrofit ease 0.15 (no circuit change), compressor fault detection 0.15 (B2), energy and grid impact 0.10 (B4) and maintainability 0.10. Cost scores are anchored on known prices: about £308 for a Testo Saveris 2 fridge kit plus an unpriced cloud licence for A [84], 100-150 TND of parts for C (project brief), and no public price for B. Moving any single weight by ±0.05 shifts the C-A gap of 1.15 by at most 0.25. The ranking flips only if EN 12830 certification is a pass/fail gate, because A can be certified and C is not. (The Phase 1 poster's option B was a diesel genset, scored 2.35 against 4.15 for C; it is now a sub-choice.) Section 7 confirms C's two trade-offs: ice covers hours, not days, and a leak is only inferred.

::: table
Table 2. Weighted comparison of the alternatives (scores 1 = poor to 5 = best; weights and scores are team judgement, ASSUMPTION).
| Criterion | Weight | A | B | C |
|---|---|---|---|---|
| Cost for a one-room SME | 0.25 | 4 | 1 | 5 |
| Retrofit ease (no circuit or controller change) | 0.15 | 5 | 1 | 4 |
| Food-safety value (log, cut forecast, ice) | 0.25 | 3 | 3 | 5 |
| Compressor fault detection | 0.15 | 1 | 4 | 4 |
| Energy and grid impact (restart, early fouling) | 0.10 | 1 | 4 | 4 |
| Maintainability and support | 0.10 | 4 | 4 | 2 |
| **Weighted score** | 1.00 | **3.15** | **2.55** | **4.30** |
:::

## 6. Solution development

### 6.1 Hardware and firmware

The box (Fig. 2a) uses an ESP32 DevKitC with four DS18B20 probes on one 1-Wire bus (room air, evaporator, condenser, ambient), a reed-switch door contact, a mains-present input from a 5 V USB charger on the room circuit through a 12 kΩ/18 kΩ divider (3.0 V on the pin; no 230 V reaches the board), an SCT-013-005 current clamp on a 1.65 V mid-rail bias, a relay output that enables the compressor contactor, and a power bank. The project brief prices the prototype at 100-150 TND. The firmware writes one row every 10 s to serial (CSV) and MQTT and raises `power_cut`/`power_back`, `door_open`, `door_alarm` (open > 120 s) and `no_cooling` events. For the staggered restart, room *i* waits *i* × 60 s after the mains return and at least the 180 s anti-short-cycle time. In TWIN mode the firmware reads its sensor values from the digital twin over MQTT (software in the loop).

### 6.2 Analytics, alerts and HACCP log

A Python package holds the analytics and the daily HACCP table (door openings, cuts, alerts sent). Its alerts reach a Streamlit dashboard and a Telegram bot over MQTT, and during a cut the owner's live view leads with the food safe-until time (Fig. 3).

- *Fault detection.* The log is cut into compressor cycles. A robust normal profile (median and 1.4826 × MAD of duty, ON/OFF times, pull-down and condenser temperature) is compared with 6 h windows. Higher duty with a hot condenser means a fouled condenser; higher duty with a weaker pull-down means a leak. The door contact and the mains sense give direct alarms.
- *Food safe-time forecast.* The limit applies to the food, but the device measures the air, so a virtual food probe (first-order lag of the air, τ_p = 2.3 h†) estimates the food. Ten minutes into a cut, a two-node air/product model runs forward with the cooling off, using the air time constant learned from past OFF phases (3.06 h on the twin), the measured ambient and the ice. The owner sees the lower end of an empirical error band whose margins were fitted on separate cuts (target coverage 0.90).

### 6.3 Digital twin v2 and corrections

The team's original model (v1: lumped room, 700 W cooling, UA 15 W/K, ice enthalpy node) reproduces its closed-form thermostat cycle (ON 36.2 min against 36.1 min in theory) and is kept for comparison. Version 2 adds, each switchable: separate air and product nodes†; compressor power from a COP model with Danfoss ½ hp R290 datasheet values [23], [24] at 230 V [42]; the Tunis-Carthage August ambient [40]; a timer defrost†; DS18B20 quantisation [41]; an anti-short-cycle delay† and run-to-run variability. The leak model is fitted to NIST undercharge data [18]. In 3 h cuts without ice (ablation runs) the food reaches 8 °C after 136 min on v2, 87 min without the two-node split and 184 min without the summer ambient.

![(a) Electrical schematic of the ESP32 front-end (no 230 V reaches the board). (b) Wokwi run of the firmware in REAL mode.](results/fig0_schematic.png; docs/figures/wokwi_sim.png|docs/figures/wokwi_run.jpg){width=10.2cm; 6.4cm}

![The owner's live view during a power cut (top of the screen): the food safe-until time is the lower end of the forecast band, shown with the tested coverage of the forecast.](docs/report/fig_live_view_cut.png){width=12.5cm}

The team's original scripts were audited (12 issues) and rerun on one twin. The door flag now requires the door contact (0 of 80 fouling and leak runs raise a false door alarm), cut alarms require the mains sense, the first food forecast (22-26 min pessimistic) was replaced, and false alarms are counted on a fresh 70-day block never used for tuning.

## 7. Validation

Table 3 lists what was checked and how. In Wokwi (REAL mode) the sketch compiles and boots, the four probes are found in role order, MQTT connects, and flipping the door, current and mains inputs gives the expected CSV rows and a `power_cut` event (Fig. 2b). The front-end voltages are hand calculations at the twin's running current (mean 2.16 A, 95th percentile 2.40 A); the CircuitJS file has not been run. All other results come from the twin.

::: table
Table 3. Validation summary.
widths: 3.9, 3.6, 7.3, 2.2
| Claim | Method | Result | Status |
|---|---|---|---|
| Firmware and events | Wokwi, REAL mode | boots, 4 probes, MQTT, rows, `power_cut` | Wokwi |
| Relay delay, TWIN mode | Wokwi | not run | Not yet |
| Front-end in ADC range | hand calculation | 0.97-2.33 V at 2.2-2.4 A; clips above 2.83 A | Hand calc. |
| Faults detected (36 h) | 160 seeded runs | fouling, door, cut 40/40; leak 19/20 (12:00), 0/20 (00:00) | Twin |
| False alarms | 70 normal days | 0 (95 % upper bound 0.30 per 7 days) | Twin |
| Food forecast | 16 cuts × 3 ice cases | bias +1.6 to +5.6 min; band 15/16, 15/16, 11/16 | Twin |
| Staggered restart | 4 rooms, 3 h cut | peak 64.0 A → 23.2 A | Twin |
| Model form | 15 published curves | RMSE 0.11-1.09 °C (no PCM), ≤ 2.26 °C (PCM) | Literature |
| Room parameters | published ranges | 2 v2 values below their range | Literature |
:::

### 7.1 Fault detection

Each fault starts at 12:00 or 00:00, with 20 seeded runs per fault and onset, and counts as detected if the first alarm comes within 36 h (Fig. 4). Median delays are 9.5 h (fouled condenser), 0.08 h (door) and 0.5 h (power cut). The refrigerant-leak result depends on when the leak starts. The rules find 19/20 runs that start at noon (median 28.3 h, when the twin has lost a median 18 % of its capacity) and none of the 20 runs that start at midnight. The leak only shows in the hot afternoon; 36 h after a night-time onset it is still inside the normal summer variability. With a 48 h window (sensitivity only) the rules find 19/20 and 20/20, and the Isolation Forest finds 19/20 of the midnight onsets. Within 36 h the Isolation Forest flags 0/40 fouled-condenser, 0/40 door, 0/40 power-cut and 1/40 leak runs. Neither method raised a false alarm in 70 fresh normal days (95 % upper bound 0.30 per 7 days). Before the fault onsets of the campaign (120 normal days) the rules raised one episode (95 % upper bound 0.28 per 7 days).

![Detection campaign on the v2 twin: detection rate within 36 h (left) and delay of the rules (right). The leak bar pools both onsets: 19/20 runs starting at 12:00 and 0/20 starting at 00:00.](results/fig4_detection_campaign.png){width=9.8cm}

### 7.2 Food safe time and PCM buffer

Over 16 cuts at different points of the thermostat cycle, the food reaches 8 °C after 138 min without ice (sd 4.1 min), 179 min with 3 kg and 219 min with 6 kg, gains of 41 and 81 min (Fig. 5). At 4 °C the times are 45, 55 and 70 min. The forecast to 8 °C is optimistic on average by 1.6 min (no ice), 3.4 min (3 kg) and 5.6 min (6 kg). Its band covers 15/16, 15/16 and 11/16 of the true times against a 0.90 target, with worst optimistic errors of 2.5, 6.5 and 10.4 min, so the 6 kg band misses its target. Without the ambient probe (25 °C assumed) the forecast becomes 30-51 min optimistic.

### 7.3 Staggered restart

With four rooms on one supply† and an inrush of 6.7 times the running current (midpoint of the datasheet range 5.9-7.5 [23], [24]), a simultaneous restart after a 3 h cut peaks at 64.0 A. Starting the compressors 60 s apart cuts the peak to 23.2 A (−64 %), while the recovery of all rooms to ≤ 4 °C barely changes (2.08 h against 2.03 h). Synchronised defrosts still end together and cause a later 58.4 A peak, which falls to 22.4 A when the defrosts are offset by 30 min. The first-hour demand ratio, 2.06, lies within the published 1.41-3.43 range [25] (plausibility check only).

![Food and air temperature during a 4 h cut with no ice, 3 kg and 6 kg of ice (one cut shown; dots mark the food at 8 °C).](results/fig5_pcm_power_cut.png){width=9.2cm}

### 7.4 Validation against published literature

*Bench scale (model form).* The first-order warming model fits 15 published warming curves digitised from [43], [47], [50] (cabinets, a freezer, a water store; Table 3). On four water-pack curves the room-plus-ice model of the forecast reaches 0.28-0.30 °C against up to 0.57 °C for the first-order fit.

*Room scale (parameters).* Fig. 6 compares the room parameters with published walk-in and component values. The fouling capacity loss and condenser temperature rise fall within the NIST ranges [18], and the ambient matches the WMO normals [40]. Several values do not. The team's original 700 W capacity and 90 % leak cap lie outside their ranges; the v2 compressor running current, 2.16 A, is below the published 2.76-3.37 A [23], [24]; and the v2 air time to 8 °C after power-off, 0.62 h, is below the 0.75-4.7 h measured on small refrigerators [5] and the single 2 h value for an empty walk-in [6] (the food node takes 138 min).

![Room-scale check: each parameter divided by the middle of its published range (log scale; grey bar = published range). Dots are the team's original (v1) room parameters (green within or comparable, orange outside); diamonds are the v2 twin values where they differ. Sources: [1], [4]-[6], [18], [23], [24], [40]-[42].](docs/report/fig5_room_checks.png){width=12.6cm}

## 8. Impact assessment

Table 4 gives the impact per room. Cost uses the STEG low-voltage non-residential tariff of 0.333-0.391 TND/kWh [26], CO₂ uses grid factors of 0.404-0.468 kg/kWh [29], [30], and the device cost is 150 TND†. The energy saving is an upper bound: the August fouling penalty (7.87 against 5.79 kWh/day) is applied over 90 unnoticed days a year, with cleaning one day after detection†. The payback is therefore a lower bound of about 25 months (24.9-29.2 depending on tariff), 76-90 months with 30 unnoticed days and 12-15 months with 180. (The Phase 1 poster assumptions gave 2.9-3.4 months; the twin-room estimate supersedes them.) Food protection makes the stronger case: one avoided loss of stock worth 150 TND pays for the device, but no published food-loss figure exists to turn this into a rate. The staggered restart also lowers the peak the grid sees when supply returns, at a time when the grid is already stretched (STEG asked for reduced use at 13:00-17:00 [32]).

::: table
Table 4. Impact at a glance (one room on the v2 twin unless stated).
widths: 3.0, 5.2, 4.3, 4.5
| Dimension | Metric | Value | Basis |
|---|---|---|---|
| Technical | Food safe time added by ice | +41 min (3 kg), +81 min (6 kg) | 16 cuts, 8 °C limit |
| Technical | Warning of a fouled condenser | median 9.5 h after onset | 40 runs |
| Technical (grid) | Restart peak, four rooms | 64.0 A → 23.2 A (−64 %) | 60 s offsets† |
| Economic | Energy cost saved | ≤ 62-72 TND/year | upper bound; [26] |
| Economic | Payback (150 TND device) | ≥ about 25 months (24.9-29.2) | lower bound |
| Economic | Break-even avoided stock loss | 150 TND per cut | device cost† |
| Environmental | Energy saved | ≤ 185 kWh/year | fouling 90 days/year† |
| Environmental | CO₂ avoided | ≤ 75-87 kg/year | [29], [30] |
:::

## 9. Limitations and path to deployment

*Limitations.* The proof of concept is simulation only (Table 3). The twin is not calibrated on a walk-in room: none of the 16 published warming curves of the bench check (15 fitted, 1 left out; 4 also fitted with the ice model) comes from a cold room, and two v2 values fall below their published ranges. A night-time leak is missed within 36 h, the leak model is extrapolated beyond about 19 % capacity loss, and the iced-evaporator fault is not simulated. The food forecast uses a virtual probe, assumes fully frozen ice, is optimistic on average, misses its 6 kg coverage target and was tested only after 12 h of normal running. The device is not certified to EN 12830 [64], and food losses are not valued.

*Path to deployment.* A deployment needs a box tested on a fridge bench with seeded faults and a food-simulant probe; forecast margins refitted on measured cuts; the remaining Wokwi checks and measured front-end voltages; a night-time leak indicator and the iced-evaporator fault; a pilot in one SME walk-in room; EN 12830 certification; and installation by a qualified electrician, since the device is a monitor, not a controller.

::: note
† Assumptions (labelled ASSUMPTION in the project configuration): food-probe time constant 2.3 h; air/product split, ice conductance, defrost settings and anti-short-cycle time of the twin; four rooms on one supply, 60 s start offsets and 0.5 s inrush; device cost 150 TND (upper end of the brief's 100-150 TND); fouling unnoticed 90 days a year and cleaned one day after detection.
:::

## References

::: refnote
Numbering follows the project-wide reference list (data/literature/ref_map.csv); only the references cited in this report are listed.
:::

<!-- REFERENCES:START -->
[1] Efficiency for Access and International Institute of Refrigeration, *Walk-in Cold Rooms: A Practitioner's Technical Guide*. Paris, France: IIR, Dec. 2023. [Online]. Available: https://efficiencyforaccess.org/wp-content/uploads/IIFIIR-Livre-Cold-storage-_modif-efficiency-AD_clic.pdf
[4] S. Arun, R. J. Boche, P. Nambiar, P. Ekka, P. Panalkar, V. Kumar, A. Roy, and S. Landini, "Numerical and experimental investigation on performance of thermal energy storage integrated micro-cold storage unit," *Appl. Sci.*, vol. 14, no. 12, Art. no. 5166, Jun. 2024, doi: 10.3390/app14125166.
[5] M. Chojnacky, W. Miller, and G. Strouse, "Thermal analysis of refrigeration systems used for vaccine storage: Report on pharmaceutical grade refrigerator and household refrigerator/freezer," NIST, Gaithersburg, MD, USA, NISTIR 7753, Sep. 2010. [Online]. Available: https://tsapps.nist.gov/publication/get_pdf.cfm?pub_id=907377
[6] Coolpack BV, "Cold storage room without power: From 2 to 32 hours of autonomy with PCM," company blog (non-peer-reviewed), n.d. [Online]. Available: https://www.coolpack.nl/en/blog/cold-storage-room-without-power-from-2-to-32-hours-of-autonomy-with-pcm/ (accessed Nov. 29, 2026).
[17] F. Alzuwaid, Y. T. Ge, S. A. Tassou, A. Raeisi, and L. Gowreesunker, "The novel use of phase change materials in a refrigerated display cabinet: An experimental investigation," *Appl. Therm. Eng.*, vol. 75, pp. 770-778, 2015, doi: 10.1016/j.applthermaleng.2014.10.028.
[18] M. Kim, W. V. Payne, P. A. Domanski, and C. J. L. Hermes, "Performance of a residential heat pump operating in the cooling mode with single faults imposed," NIST, Gaithersburg, MD, USA, NISTIR 7350, 2006. [Online]. Available: https://nvlpubs.nist.gov/nistpubs/ir/2006/ir7350.pdf
[23] Danfoss, "NPY12RAa, R290, 220-240 V 50 Hz compressor datasheet." [Online]. Available: https://lightcommercialrefrigeration.danfoss.com/pdf/danfoss_NPY12RAa_R290_220_50.pdf
[24] Danfoss, "NPT14RA, R290, 220-240 V 50 Hz compressor datasheet." [Online]. Available: https://lightcommercialrefrigeration.danfoss.com/pdf/danfoss_NPT14RA_R290_220_50.pdf
[25] F. Bu, K. Dehghanpour, Z. Wang, and Y. Yuan, "A data-driven framework for assessing cold load pick-up demand in service restoration," *IEEE Trans. Power Syst.*, vol. 34, no. 6, pp. 4739-4750, Nov. 2019, doi: 10.1109/TPWRS.2019.2922333. Preprint: arXiv:1810.05734.
[26] FIPA-Tunisia, "Coûts des facteurs, 1er semestre 2025," Jan. 2025 (electricity tables sourced from STEG, pp. 4-6). [Online]. Available: https://investintunisia.tn/wp-content/uploads/2025/01/Couts-des-facteurs-FIPA-FR-Janvier-2025-1.pdf
[29] IFI Technical Working Group on GHG Accounting, "The IFI dataset of default grid factors v.2.0," Jul. 2019. [Online]. Available: https://unfccc.int/sites/default/files/resource/Harmonized_Grid_Emission_factor_data_set.pdf
[30] EPIC Deploy, "Multi-country cooling assessment: Tunisia," 2026. [Online]. Available: https://epic-deploy.energy-base.org/wp-content/uploads/2026/07/Tunisia-Final-report-2.pdf
[32] *La Presse* (via AllAfrica), "Coupures d'électricité – la STEG évoque des coupures liées à la canicule," Jul. 16, 2026. [Online]. Available: https://fr.allafrica.com/stories/202607160381.html
[33] *La Presse* (via AllAfrica), "Jusqu'à 50 millions de dinars de pertes – le prix caché des coupures d'électricité au pays," Jul. 17, 2026. [Online]. Available: https://fr.allafrica.com/stories/202607170262.html
[34] Mosaïque FM, "Coupures d'électricité : 70 % des restaurants impactés," Jul. 27, 2026. [Online]. Available: https://www.mosaiquefm.net/mobile/fr/national-tunisie/1525350/coupures-d-electricite-70-des-restaurants-impactes
[35] *Regulation (EC) No 853/2004 laying down specific hygiene rules for food of animal origin*, Annex III (as published on legislation.gov.uk; EU text: CELEX 32004R0853). [Online]. Available: https://www.legislation.gov.uk/eur/2004/853/annex/III
[36] *The Food Safety and Hygiene (England) Regulations 2013*, SI 2013/2996, Schedule 4. [Online]. Available: https://www.legislation.gov.uk/uksi/2013/2996/schedule/4
[37] U.S. Food and Drug Administration, *Food Code 2022*, §3-501.16. [Online]. Available: https://www.fda.gov/media/164194/download
[40] World Meteorological Organization, "WMO Climatological Standard Normals for 1991-2020," NOAA National Centers for Environmental Information, NCEI Accession 0253808, v3.3, station file TUNIS_CARTHAGE (WMO 60715). [Online]. Available: https://www.ncei.noaa.gov/data/oceans/archive/arc0216/0253808/3.3/data/0-data/Region-1-WMO-Normals-9120/Tunisia/CSV/TunisCarthage_60715.csv (accessed Nov. 29, 2026).
[41] Maxim Integrated (now Analog Devices), "DS18B20 Programmable Resolution 1-Wire Digital Thermometer," datasheet. [Online]. Available: https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf.
[42] *IEC Standard Voltages*, IEC 60038:2009, International Electrotechnical Commission, Geneva, Switzerland, 2009. [Online]. Available: https://webstore.iec.ch/publication/153.
[43] B. Kiran-Yildirim, "Performance evaluation of a laboratory-scale cooling system as a household refrigerator with phase change materials," *Energy Sources, Part A: Recovery, Utilization, and Environmental Effects*, vol. 44, no. 3, pp. 5852-5867, 2022, doi: 10.1080/15567036.2022.2089300.
[47] B. Gin, M. M. Farid, and P. K. Bansal, "Modelling of phase change material implemented into cold storage application," in *Proc. Int. High Performance Buildings Conf.*, Purdue University, 2010. [Online]. Available: http://docs.lib.purdue.edu/ihpbc/55
[50] L. Mane and P. Patil, "Temperature behavior/characteristics of stored water and phase change material in the household refrigerator," *U.P.B. Sci. Bull., Series D*, vol. 87, no. 3, pp. 81-92, 2025. [Online]. Available: https://www.scientificbulletin.upb.ro/static/pdfs/rez052_494404.pdf
[64] *Temperature Recorders for the Transport, Storage and Distribution of Temperature Sensitive Goods – Tests, Performance, Suitability*, EN 12830:2018, CEN, 2018. [Online]. Available: https://www.evs.ee/en/evs-en-12830-2018
[67] FAO and WHO, *General Principles of Food Hygiene*, Codex Alimentarius Code of Practice CXC 1-1969 (rev. 2022). Rome, Italy: FAO/WHO, 2023, doi: 10.4060/cc6125en.
[68] *Food Safety Management Systems – Requirements for Any Organization in the Food Chain*, ISO 22000:2018, ISO, 2018. [Online]. Available: https://www.iso.org/standard/65464.html
[69] European Commission, "Commission Regulation (EC) No 37/2005 of 12 January 2005 on the monitoring of temperatures in the means of transport, warehousing and storage of quick-frozen foodstuffs intended for human consumption," *Off. J. Eur. Union*, vol. L 10, pp. 18–19, 2005. [Online]. Available: https://eur-lex.europa.eu/eli/reg/2005/37/oj/eng
[70] *Refrigerating Systems and Heat Pumps – Safety and Environmental Requirements – Part 1: Basic Requirements, Definitions, Classification and Selection Criteria*, EN 378-1:2016+A1:2020, CEN, 2020. [Online]. Available: https://shop.standards.ie/en-ie/standards/en-378-1-2016-a1-2020-329322_saig_cen_cen_2896130
[73] Ministère de l'agriculture (Tunisie), "Arrêté du ministre de l'agriculture du 4 janvier 2013, fixant les conditions sanitaires pour la création des établissements de traitement, de transformation et de stockage des viandes et abats," *Journal Officiel de la République Tunisienne*, 2013. [Online]. Available: https://faolex.fao.org/docs/pdf/tun132805.pdf
[76] A. D. Litch *et al.*, "Extended cold (battery backup) refrigerator," U.S. Patent 8 033 134 B2, Oct. 11, 2011. [Online]. Available: https://patents.google.com/patent/US8033134B2/en
[77] G. A. Ehlers, Sr., "Refrigeration monitor unit," U.S. Patent Appl. 2011/0130887 A1, Jun. 2, 2011. [Online]. Available: https://patents.google.com/patent/US20110130887A1/en
[78] B. M. Elwood, "Programmable electronic start-up delay for refrigeration units," U.S. Patent 6 119 469 A, Sep. 19, 2000. [Online]. Available: https://patents.google.com/patent/US6119469A/en
[80] R. Davis, L. Lewis, and A. Slade, "Control system and related methods for refrigeration and freezer units," U.S. Patent 6 354 093 B2, Mar. 12, 2002. [Online]. Available: https://patents.google.com/patent/US6354093B2/en
[82] H. M. Pham, "Refrigeration monitoring system and method," U.S. Patent 9 651 286 B2, May 16, 2017. [Online]. Available: https://patents.google.com/patent/US9651286B2/en
[83] H. Bessho *et al.*, "Thermal energy storage member and storage container using the same, and refrigerator using the same," U.S. Patent 10 823 477 B2, Nov. 3, 2020. [Online]. Available: https://patents.google.com/patent/US10823477B2/en
[84] Testo SE & Co., "Testo Saveris 2 – Fridge monitoring kit, Wi-Fi temperature data logger (0572 2103)," RS Components UK product page. [Online]. Available: https://uk.rs-online.com/web/p/data-loggers/1450238
[85] Danfoss, "Alsense Food Retail." [Online]. Available: https://www.danfoss.com/en/products/dcs/monitoring-and-services/alsense-food-retail
[87] Copeland, "Site Supervisor." [Online]. Available: https://www.copeland.com/en-gb/products/controls-monitoring-systems/facility-and-system-controls/site-supervisor
[88] Monnit Corp., "Cold chain temperature monitoring systems." [Online]. Available: https://www.monnit.com/temperature-monitoring/cold-chain
<!-- REFERENCES:END -->
