# Cold-Room Guardian: Predictive Maintenance and Power-Cut Resilience for Walk-in Cold Rooms in Tunisian Food SMEs

::: subtitle
TSYP14 IEEE IAS Technical Challenge, Phase 2 technical report. Focus area: Resilient Industrial Systems.
:::

::: authors
Team 7ARA YAGHORT
:::

::: abstract
**Abstract.** In Tunisian food SMEs, walk-in cold rooms are checked by hand, and the summer 2026 load shedding made every power cut a food-safety risk. Cold-Room Guardian is a clamp-on ESP32 monitor that detects compressor faults, forecasts during a cut how long the food stays below 8 °C, accounts for an ice (PCM) buffer, staggers the compressor restart, keeps a digital HACCP log and alerts the owner by dashboard and Telegram. The proof of concept is simulation only: a digital twin of a small walk-in room in a Tunis August climate, the firmware run in Wokwi, and a hand-calculated analog front-end. On the twin, a fouled condenser, an open door and a power cut are each detected in 40/40 runs; a refrigerant leak is found within 36 h in 19/20 runs when it starts at noon but in 0/20 when it starts at midnight; no false alarm occurred in 70 fresh normal days (95 % upper bound 0.30 per 7 days). The food forecast is optimistic by 1.6-5.6 min on average, and its 6 kg-ice band covers 11/16 cuts against a 0.90 target. 6 kg of ice adds 81 min of safe time.
:::

## 1. Industrial problem

Small Tunisian food companies (dairies, pastry workshops, fish and meat processors) store their products in walk-in cold rooms. In summer 2026 STEG ran nationwide, unannounced rotating cuts and asked customers to reduce use between 13:00 and 17:00, when demand was about 30 % above normal [32]. One economist estimated the direct losses of the cuts at more than 50 million TND [33], and the restaurateurs' chamber reported that about 70 % of restaurants were affected [34]. No published figure of food lost in cold rooms was found, so this report does not invent one. Record keeping is also a legal duty: Tunisian meat establishments must run automatic temperature recorders in frozen-storage rooms above 10 m³ and keep the records for a year [73], while the project brief observes paper logs in practice.

The problem has two sides. *Resilience:* during a cut nobody knows how long the food stays safe, so staff open the door to check (which warms the room) or discard stock. *Efficiency:* a fouled condenser or a refrigerant leak stays hidden until breakdown while it raises the energy use. Scope: one chilled room (set point 3 °C, band 2-4 °C) with its existing condensing unit, which is not modified.

## 2. Process mapping (AS-IS)

The Phase 1 poster mapped the current process as a swimlane (operation, maintenance, grid outage), summarised in Fig. 1. A person reads a thermometer two or three times a day and fills a paper HACCP log; the compressor runs on its thermostat and nothing is recorded; repairs follow failures; after a cut every compressor restarts at once. Four bottlenecks follow:

- **B1, no continuous data:** intermittent manual readings, no compressor data.
- **B2, hidden faults:** corrective-only maintenance, so faults and energy drift stay hidden.
- **B3, unknown safe time:** during a cut the door is opened to check; food is kept at risk or discarded.
- **B4, simultaneous restart:** inrush current and a demand peak when the grid is weakest.

![AS-IS process (top) and the TO-BE process with Cold-Room Guardian (bottom).](results/fig1_asis_tobe.png){width=7.6cm}

## 3. Research and state of the art

*Scientific literature.* A practitioner's guide [1] describes walk-in rooms. Measured hold-over data are rare: a 3.4 m³ micro cold room with thermal storage [4], vaccine refrigerators that pass 8 °C 0.75-4.7 h after a power-off [5], and a non-peer-reviewed vendor value of 2 h for an empty walk-in [6]. Phase-change materials extend the hold-over of cabinets and coolers [16], [17]; no peer-reviewed measurement on a chilled walk-in room with ice was found. Single-fault tests show that condenser fouling and undercharge shift the condensing and evaporating temperatures, the capacity and the cycling [18]; model-based fault detection for commercial coolers [22] needs pressure sensors and expert tuning. Cold-load pick-up ratios after an outage lie between 1.41 and 3.43 on residential feeders [25].

*Standards and regulations.* Temperature recorders for temperature-sensitive goods are specified by EN 12830 [64], with companion standards for thermometers and periodic verification. The Codex hygiene principles [67] and ISO 22000 [68] make cold-storage temperature a monitored control point with records. In the EU, Regulation (EC) No 37/2005 [69] requires recorders complying with these standards for quick-frozen food, with records kept a year (FAOLEX lists it as repealed and EUR-Lex as amended, so its status must be checked). In Tunisia, Art. 24 of the arrêté of 4 January 2013 [73] requires, in meat establishments, automatic recorders in every frozen-storage room above 10 m³, with dated records kept a year on paper or computer media; the arrêté of 16 October 2023 [74] sets storage temperatures for fishery products. EN 378 [70] governs the refrigerating circuit, which the retrofit does not touch. No Tunisian (INNORPI) standard on cold-room temperature was found. The 8 °C headline limit meets the UK chill-holding rule [36] but is above the EU limit for fresh meat (7 °C) [35] and the US 5 °C rule [37], so 4 °C is kept as a sensitivity limit. [64], [67], [68] and [70] were checked through catalogue listings only.

*Patents.* Each patent found covers one function: a battery-backed refrigerator that displays the time before a spoilage temperature is reached during an outage [76]; a monitor application whose claims, as shown in a third-party listing, cover computing the spoilage time during an interruption [77]; programmable restart delays [78]; leak and dirty-condenser alarms from run time and circuit temperatures [80], [81]; charge level from compressor current plus a liquid-line probe [82]; and PCM packs that keep a cabinet cold after a power failure [83]. Most have expired. This is not a freedom-to-operate opinion.

*Industrial practice.* Cloud loggers [84], [88], [89] record air temperature, alarm on thresholds and produce the HACCP record. Supervisory systems from controller makers [85]-[87] add alarm management, HACCP reports and paid remote diagnostics, but assume the maker's controllers. None of the six products checked publishes a food safe-time forecast during a cut or a staggered restart for a retrofit room.

**Gap.** No low-cost retrofit combines compressor fault detection, a tested food safe-time forecast, thermal buffering, a staggered restart and a digital HACCP log for SME cold rooms.

## 4. Solution exploration

Three system-level alternatives were explored:

- **A, cloud logger plus manual procedures** [84], [88], [89]: meets the recording duty of [69], [73] and can be certified to EN 12830 [64], but does not see the compressor, gives no forecast during a cut, and its router loses power during load shedding too (ASSUMPTION).
- **B, controller or BMS replacement** [85]-[87]: the most capable option (defrost and setpoint control, diagnostics, programmable restart delay), but it replaces the room controller, needs a refrigeration technician, and its price is not public (ASSUMPTION: high for a one-room SME).
- **C, ESP32 retrofit guardian (this work):** clamp-on sensing and a restart relay, with fault rules, the food forecast, an ice buffer, a HACCP log and Telegram alerts.

Two sub-choices were made inside C. For backup, ice packs were preferred to a UPS, which must carry the compressor inrush and costs 5 to more than 20 times as much per kWh as thermal storage [1], and to a diesel genset, which covers long cuts but adds capex, fuel and emissions (it stays complementary for critical sites). For detection, rules on cycle features were preferred to fixed air thresholds, which react only once the air has warmed, and to a purely data-driven model, which needs labelled fault data SMEs do not have; an Isolation Forest is kept as a second opinion.

## 5. Comparative analysis

The alternatives were scored on six weighted criteria (Table 1); weights and scores are team judgement (ASSUMPTION). C scores 4.30 against 3.15 for A and 2.55 for B. Moving any single weight by ±0.05 shifts the C-A gap of 1.15 by at most 0.25, so C stays first; the ranking flips only if EN 12830 certification is a pass/fail gate, because A can be certified and C is not. The Phase 1 poster had a diesel genset as B (A 3.15, B 2.35, C 4.15); backup power is now a sub-choice. The two stated trade-offs of C (ice covers hours, not days; a leak is only inferred) are confirmed in Section 7.

::: table
Table 1. Weighted comparison of the alternatives (scores 1 = poor to 5 = best; team judgement).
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

![(a) Electrical schematic of the ESP32 front-end. (b) Wokwi run in REAL mode: boot, MQTT connected and the first CSV row.](results/fig0_schematic.png; docs/figures/wokwi_run.jpg){width=11.2cm; 5.4cm}

The box (Fig. 2a) uses an ESP32 DevKitC with four DS18B20 probes on one 1-Wire bus (room air, evaporator, condenser, ambient), a reed-switch door contact, a mains-present input from a 5 V USB charger on the room circuit through a 12 kΩ/18 kΩ divider (3.0 V on the pin; no 230 V reaches the board), an SCT-013-005 current clamp on a 1.65 V mid-rail bias, a relay output that enables the compressor contactor, and a power bank. The project brief prices the prototype at 100-150 TND. The firmware writes one row every 10 s to serial (CSV) and MQTT and raises `power_cut`/`power_back`, `door_open`, `door_alarm` (open > 120 s) and `no_cooling` events. For the staggered restart, room *i* waits *i* × 60 s after the mains return and at least the 180 s anti-short-cycle time. In TWIN mode the firmware reads its sensor values from the digital twin over MQTT (software in the loop).

### 6.2 Analytics, alerts and HACCP log

A Python package holds the analytics; its alerts feed a Streamlit dashboard and a Telegram bot through a written MQTT interface contract.

- **Fault detection.** The log is cut into compressor cycles. A robust normal profile (median and 1.4826 × MAD of duty, ON/OFF times, pull-down, condenser temperature) is compared with 6 h windows: higher duty with a hot condenser means a fouled condenser; higher duty with a weaker pull-down means a leak. The door contact and mains sense give direct alarms.
- **Food safe-time forecast.** The device measures the air, but the limit applies to the food. A virtual food probe (first-order lag of the air, τ_p = 2.3 h, ASSUMPTION) estimates the food. Ten minutes into a cut, a two-node air/product model is integrated forward with the cooling off, using the air time constant learned from past OFF phases (3.06 h on the twin), the ambient from the fourth probe and the ice. The owner sees the lower end of an empirical error band whose margins were fitted on separate cuts (target coverage 0.90).
- **HACCP log.** A daily table of door openings, cuts and alerts sent.

### 6.3 Digital twin v2 and corrections

The team's original model (v1: lumped room, 700 W cooling, UA 15 W/K, ice enthalpy node) reproduces its closed-form thermostat cycle (ON 36.2 min against 36.1 min in theory) and is kept for comparison. v2 adds, each switchable: separate air and product nodes; compressor power from a COP model with Danfoss ½ hp R290 datasheet values [23], [24]; the Tunis-Carthage August ambient [40]; a timer defrost; DS18B20 quantisation; an anti-short-cycle delay and run-to-run variability. The leak model is fitted to NIST undercharge data [18]; unsourced values are labelled ASSUMPTION. In 3 h cuts without ice the food reaches 8 °C after 136 min on v2, 87 min without the two-node split and 184 min without the summer ambient.

The team's original scripts were audited (12 issues logged; the detection, safe-time and PCM scripts simulated three different rooms) and rerun on one twin. Long leak and fouling cycles were flagged as door openings; the door flag now requires the door contact, and 0 of the 80 fouled-condenser and leak runs raise a false door alarm. A timer defrost could look like a power cut; cut alarms now require the mains sense. The first food forecast was 22-26 min pessimistic and was replaced by the two-node model. Thresholds come from normal runs only; because an earlier held-out block was inspected while debugging, false alarms are counted on a fresh 70-day block never examined. The Phase 1 impact figures used an assumed tariff and grid factor and are recomputed in Section 8.

## 7. Validation

**What was run.** In Wokwi (30 Nov 2026, REAL mode) four things were verified: the sketch compiles and boots, the four DS18B20 probes are found in the right role order, MQTT connects to the public broker (one drop and automatic reconnect seen), and the first CSV row is written (Fig. 2b). Not yet verified: probe sliders, the door, cut and `no_cooling` events, relay timing, MQTT payload schemas and TWIN mode. The CircuitJS front-end has not been opened in CircuitJS; by hand calculation the clamp signal stays within 0.97-2.33 V at the twin's 2.2-2.4 A, and the ADC clips above about 2.83 A rms, so inrush is not measured. All detection, safe-time, PCM and restart results come from the twin.

### 7.1 Fault detection

Each fault starts at 12:00 or 00:00, with 20 seeded runs per fault and onset; a fault counts as detected if the first alarm comes within 36 h (Fig. 3). Fouled condenser: 40/40 (median delay 9.5 h). Door left open: 40/40 (0.08 h). Power cut: 40/40 (0.5 h). The **refrigerant leak must be read per onset**: 19/20 runs that start at noon are found (median 28.3 h, when the twin has lost a median 18 % of its capacity), but **0/20 runs that start at midnight**. The leak only shows in the hot afternoon; a night-time leak is still inside the normal summer variability 36 h later. With a 48 h window (sensitivity only) the counts are 19/20 and 20/20. The Isolation Forest adds almost nothing (0/40, 1/40, 0/40 and 0/40 runs for the same faults). Neither method raised a false alarm in 70 fresh normal days (95 % upper bound 0.30 per 7 days). Before the fault onsets of the campaign (120 normal days) the rules raised 1 episode (95 % upper bound 0.28 per 7 days).

![Detection campaign on the v2 twin: detection rate within 36 h (left) and delay of the rules (right).](results/fig4_detection_campaign.png){width=10.5cm}

### 7.2 Food safe time and PCM buffer

![Food and air temperature during a 4 h cut with no ice, 3 kg and 6 kg of ice (one cut shown; dots mark the food at 8 °C).](results/fig5_pcm_power_cut.png){width=9.2cm}

Over 16 cuts at different points of the thermostat cycle, the food reaches 8 °C after 138 min without ice (sd 4.1 min), 179 min with 3 kg and 219 min with 6 kg: gains of 41 and 81 min (Fig. 4). At 4 °C the times are 45, 55 and 70 min. The forecast to 8 °C is optimistic on average by 1.6 min (no ice), 3.4 min (3 kg) and 5.6 min (6 kg). Its band covers 15/16, 15/16 and **11/16** of the true times against a 0.90 target, with worst optimistic errors of 2.5, 6.5 and **10.4 min**: the 6 kg band misses its target. Without the ambient probe (25 °C assumed) the forecast becomes 30-51 min optimistic.

### 7.3 Staggered restart

Four rooms share one supply (ASSUMPTION); the inrush is 6.7 times the running current, the midpoint of the datasheet range 5.9-7.5 [23], [24]. After a 3 h cut a simultaneous restart peaks at 64.0 A; starting the compressors 60 s apart cuts the peak to 23.2 A (−64 %), while the recovery of all rooms to ≤ 4 °C barely changes (2.08 h against 2.03 h). Synchronised defrosts still end together and cause a later 58.4 A peak, which falls to 22.4 A when the defrosts are offset by 30 min. The first-hour demand ratio, 2.06, lies within the published 1.41-3.43 range [25] (plausibility check only).

![Literature validation. Top: first-order and room-plus-ice fits to a published 72 L cabinet curve [43]. Bottom: twin parameters against published ranges.](results/fig7_literature_validation.png){width=8.6cm}

### 7.4 Validation against published literature

*Bench scale (model form).* The first-order warming model fits 15 digitised curves of Group 3's dataset (cabinets, a freezer, a water store) with RMSE 0.11-1.09 °C without PCM and up to 2.26 °C with PCM (e.g. [43]). On four water-pack curves the room-plus-ice model of the forecast reaches 0.28-0.30 °C, against up to 0.57 °C for the first-order fit (Fig. 5).

*Room scale (parameters).* The fouling capacity loss and condenser temperature rise fall within the NIST ranges [18], and the ambient matches the WMO normals [40]. Several values do not: the team's 700 W cooling capacity is below published walk-in capacities and ½ hp compressor ratings [1], [4], [6], [23], [24]; the team's leak cap (90 % capacity loss) is far above the NIST range of 5.9-19 % [18]; the **v2 compressor running current, 2.16 A, is below the published 2.76-3.37 A** [23], [24]; and the **v2 air time to 8 °C after power-off, 0.62 h, is below the 0.75-4.7 h measured on small refrigerators** [5] and the single 2 h value for an empty walk-in [6] (the food node takes 138 min).

## 8. Impact assessment

Both scenarios use the STEG low-voltage non-residential tariff of 0.333-0.391 TND/kWh [26], [27], grid factors of 0.404-0.468 kg CO₂/kWh [29], [30] and a device cost of 150 TND (ASSUMPTION: upper end of the brief's range).

- **Poster unit (Phase 1 assumptions):** a 3 kW unit at 0.60 duty with 10 % saved gives 1 577 kWh, 525-617 TND and 637-738 kg CO₂ per year, and a 2.9-3.4 month payback. These figures rest entirely on the poster's assumptions.
- **Twin room:** 5.79 kWh/day normally, 7.87 kWh/day with a fouled condenser. Assuming fouling stays unnoticed 90 days a year without the monitor and is cleaned one day after detection with it, with the August penalty, the saving is an *upper bound*: at most 185 kWh, 62-72 TND and 75-87 kg CO₂ per year. The payback is therefore a *lower bound*: **at least 25 months** (24.9-29.2). With 30 unnoticed days it is at least 76-90 months; with 180 days, at least 12-15 months.

The stronger economic case is food protection: one avoided loss of stock worth at least 150 TND pays for the device, but no published food-loss figure exists to turn this into a rate. Technically, the owner knows the food safe time without opening the door, ice adds 41-81 min, and the restart peak falls by 64 %.

## 9. Limitations and path to deployment

**Limitations.** The proof of concept is simulation only: no physical prototype exists, Wokwi verified build, boot, probes, MQTT and the first row only, and the CircuitJS values are hand calculations. The twin is not calibrated on a walk-in room: the air/product split, ice conductance, defrost settings and anti-short-cycle time are assumptions, only one of the 19 literature curves comes from a cold room, and two v2 values (running current, air time to 8 °C) fall below their published ranges. A night-time leak is missed within 36 h, the leak model is extrapolated beyond about 19 % capacity loss, and the iced-evaporator fault is not simulated. The food forecast relies on a virtual probe with an assumed time constant, assumes fully frozen ice at the cut, is optimistic on average, misses its 6 kg coverage target and was tested only on cuts after 12 h of normal running. The device is not certified to EN 12830 [64]. The saving is an upper bound and the payback a lower bound; food losses are not valued.

**Path to deployment.** Before a real room relies on these alerts, a deployment needs: a built box tested on a fridge bench with seeded faults (covered condenser, door ajar, unplugged with and without ice packs) and a food-simulant probe; forecast margins refitted on measured cuts; the remaining Wokwi checks and measured front-end voltages; an ambient-compensated leak indicator for night-time onsets and the iced-evaporator fault; a pilot in one SME walk-in room whose measured warming curve and running current settle the two out-of-range values; EN 12830 certification of the recorder; and installation by a qualified electrician, since the device is a monitor and does not replace the room's own controls.

## References

::: refnote
Numbering follows the project-wide reference list (data/literature/ref_map.csv); only the references cited in this report are listed.
:::

<!-- REFERENCES:START -->
[1] Efficiency for Access and International Institute of Refrigeration, *Walk-in Cold Rooms: A Practitioner's Technical Guide*. Paris, France: IIR, Dec. 2023. [Online]. Available: https://efficiencyforaccess.org/wp-content/uploads/IIFIIR-Livre-Cold-storage-_modif-efficiency-AD_clic.pdf
[4] S. Arun, R. J. Boche, P. Nambiar, P. Ekka, P. Panalkar, V. Kumar, A. Roy, and S. Landini, "Numerical and experimental investigation on performance of thermal energy storage integrated micro-cold storage unit," *Appl. Sci.*, vol. 14, no. 12, Art. no. 5166, Jun. 2024, doi: 10.3390/app14125166.
[5] M. Chojnacky, W. Miller, and G. Strouse, "Thermal analysis of refrigeration systems used for vaccine storage: Report on pharmaceutical grade refrigerator and household refrigerator/freezer," NIST, Gaithersburg, MD, USA, NISTIR 7753, Sep. 2010. [Online]. Available: https://tsapps.nist.gov/publication/get_pdf.cfm?pub_id=907377
[6] Coolpack BV, "Cold storage room without power: From 2 to 32 hours of autonomy with PCM," company blog (non-peer-reviewed), n.d. [Online]. Available: https://www.coolpack.nl/en/blog/cold-storage-room-without-power-from-2-to-32-hours-of-autonomy-with-pcm/ (accessed Nov. 29, 2026).
[16] E. Oró, L. Miró, M. M. Farid, and L. F. Cabeza, "Improving thermal performance of freezers using phase change materials," *Int. J. Refrig.*, vol. 35, no. 4, pp. 984-991, 2012 (abstract via IIR FRIDOC).
[17] F. Alzuwaid, Y. T. Ge, S. A. Tassou, A. Raeisi, and L. Gowreesunker, "The novel use of phase change materials in a refrigerated display cabinet: An experimental investigation," *Appl. Therm. Eng.*, vol. 75, pp. 770-778, 2015, doi: 10.1016/j.applthermaleng.2014.10.028.
[18] M. Kim, W. V. Payne, P. A. Domanski, and C. J. L. Hermes, "Performance of a residential heat pump operating in the cooling mode with single faults imposed," NIST, Gaithersburg, MD, USA, NISTIR 7350, 2006. [Online]. Available: https://nvlpubs.nist.gov/nistpubs/ir/2006/ir7350.pdf
[22] A. Wichman and J. E. Braun, "Fault detection and diagnostics for commercial coolers and freezers," *HVAC&R Res.*, vol. 15, no. 1, pp. 77-99, 2009 (not accessed).
[23] Danfoss, "NPY12RAa, R290, 220-240 V 50 Hz compressor datasheet." [Online]. Available: https://lightcommercialrefrigeration.danfoss.com/pdf/danfoss_NPY12RAa_R290_220_50.pdf
[24] Danfoss, "NPT14RA, R290, 220-240 V 50 Hz compressor datasheet." [Online]. Available: https://lightcommercialrefrigeration.danfoss.com/pdf/danfoss_NPT14RA_R290_220_50.pdf
[25] F. Bu, K. Dehghanpour, Z. Wang, and Y. Yuan, "A data-driven framework for assessing cold load pick-up demand in service restoration," *IEEE Trans. Power Syst.*, vol. 34, no. 6, pp. 4739-4750, Nov. 2019, doi: 10.1109/TPWRS.2019.2922333. Preprint: arXiv:1810.05734.
[26] FIPA-Tunisia, "Coûts des facteurs, 1er semestre 2025," Jan. 2025 (electricity tables sourced from STEG, pp. 4-6). [Online]. Available: https://investintunisia.tn/wp-content/uploads/2025/01/Couts-des-facteurs-FIPA-FR-Janvier-2025-1.pdf
[27] STEG, "Les tarifs d'électricité." [Online]. Available: https://www.steg.com.tn/fr/page/les-tarifs-d%C3%A9lectricit%C3%A9 (accessed Nov. 29, 2026).
[29] IFI Technical Working Group on GHG Accounting, "The IFI dataset of default grid factors v.2.0," Jul. 2019. [Online]. Available: https://unfccc.int/sites/default/files/resource/Harmonized_Grid_Emission_factor_data_set.pdf
[30] EPIC Deploy, "Multi-country cooling assessment: Tunisia," 2026. [Online]. Available: https://epic-deploy.energy-base.org/wp-content/uploads/2026/07/Tunisia-Final-report-2.pdf
[32] *La Presse* (via AllAfrica), "Coupures d'électricité – la STEG évoque des coupures liées à la canicule," Jul. 16, 2026. [Online]. Available: https://fr.allafrica.com/stories/202607160381.html
[33] *La Presse* (via AllAfrica), "Jusqu'à 50 millions de dinars de pertes – le prix caché des coupures d'électricité au pays," Jul. 17, 2026. [Online]. Available: https://fr.allafrica.com/stories/202607170262.html
[34] Mosaïque FM, "Coupures d'électricité : 70 % des restaurants impactés," Jul. 27, 2026. [Online]. Available: https://www.mosaiquefm.net/mobile/fr/national-tunisie/1525350/coupures-d-electricite-70-des-restaurants-impactes
[35] *Regulation (EC) No 853/2004 laying down specific hygiene rules for food of animal origin*, Annex III (as published on legislation.gov.uk; EU text: CELEX 32004R0853). [Online]. Available: https://www.legislation.gov.uk/eur/2004/853/annex/III
[36] *The Food Safety and Hygiene (England) Regulations 2013*, SI 2013/2996, Schedule 4. [Online]. Available: https://www.legislation.gov.uk/uksi/2013/2996/schedule/4
[37] U.S. Food and Drug Administration, *Food Code 2022*, §3-501.16. [Online]. Available: https://www.fda.gov/media/164194/download
[40] World Meteorological Organization, "WMO Climatological Standard Normals for 1991-2020," NOAA National Centers for Environmental Information, NCEI Accession 0253808, v3.3, station file TUNIS_CARTHAGE (WMO 60715). [Online]. Available: https://www.ncei.noaa.gov/data/oceans/archive/arc0216/0253808/3.3/data/0-data/Region-1-WMO-Normals-9120/Tunisia/CSV/TunisCarthage_60715.csv (accessed Nov. 29, 2026).
[43] Kiran-Yildirim 2022. [Online]. Available: doi:10.1080/15567036.2022.2089300 | OA PDF: https://openaccess.marmara.edu.tr/bitstreams/3525e545-a751-4567-994c-a764b2b837c6/download. [citation details to be completed by the team]
[64] *Temperature Recorders for the Transport, Storage and Distribution of Temperature Sensitive Goods – Tests, Performance, Suitability*, EN 12830:2018, CEN, 2018. [Online]. Available: https://www.evs.ee/en/evs-en-12830-2018
[67] FAO and WHO, *General Principles of Food Hygiene*, Codex Alimentarius Code of Practice CXC 1-1969 (rev. 2022). Rome, Italy: FAO/WHO, 2023, doi: 10.4060/cc6125en.
[68] *Food Safety Management Systems – Requirements for Any Organization in the Food Chain*, ISO 22000:2018, ISO, 2018. [Online]. Available: https://www.iso.org/standard/65464.html
[69] European Commission, "Commission Regulation (EC) No 37/2005 of 12 January 2005 on the monitoring of temperatures in the means of transport, warehousing and storage of quick-frozen foodstuffs intended for human consumption," *Off. J. Eur. Union*, vol. L 10, pp. 18–19, 2005. [Online]. Available: https://eur-lex.europa.eu/eli/reg/2005/37/oj/eng
[70] *Refrigerating Systems and Heat Pumps – Safety and Environmental Requirements – Part 1: Basic Requirements, Definitions, Classification and Selection Criteria*, EN 378-1:2016+A1:2020, CEN, 2020. [Online]. Available: https://shop.standards.ie/en-ie/standards/en-378-1-2016-a1-2020-329322_saig_cen_cen_2896130
[73] Ministère de l'agriculture (Tunisie), "Arrêté du ministre de l'agriculture du 4 janvier 2013, fixant les conditions sanitaires pour la création des établissements de traitement, de transformation et de stockage des viandes et abats," *Journal Officiel de la République Tunisienne*, 2013. [Online]. Available: https://faolex.fao.org/docs/pdf/tun132805.pdf
[74] Ministère de l'agriculture, des ressources hydrauliques et de la pêche maritime (Tunisie), "Arrêté du 16 octobre 2023, modifiant l'arrêté du 28 novembre 1995 fixant les conditions d'entreposage et de transport des produits de la pêche," *Journal Officiel de la République Tunisienne*, 2023. [Online]. Available: https://faolex.fao.org/docs/pdf/tun234799.pdf
[76] A. D. Litch *et al.*, "Extended cold (battery backup) refrigerator," U.S. Patent 8 033 134 B2, Oct. 11, 2011. [Online]. Available: https://patents.google.com/patent/US8033134B2/en
[77] G. A. Ehlers, Sr., "Refrigeration monitor unit," U.S. Patent Appl. 2011/0130887 A1, Jun. 2, 2011. [Online]. Available: https://patents.google.com/patent/US20110130887A1/en
[78] B. M. Elwood, "Programmable electronic start-up delay for refrigeration units," U.S. Patent 6 119 469 A, Sep. 19, 2000. [Online]. Available: https://patents.google.com/patent/US6119469A/en
[80] R. Davis, L. Lewis, and A. Slade, "Control system and related methods for refrigeration and freezer units," U.S. Patent 6 354 093 B2, Mar. 12, 2002. [Online]. Available: https://patents.google.com/patent/US6354093B2/en
[81] A. Singh, T. J. Mathews, and S. T. Woodworth, "System and method for monitoring a condenser of a refrigeration system," U.S. Patent 7 490 477 B2, Feb. 17, 2009. [Online]. Available: https://patents.google.com/patent/US7490477B2/en
[82] H. M. Pham, "Refrigeration monitoring system and method," U.S. Patent 9 651 286 B2, May 16, 2017. [Online]. Available: https://patents.google.com/patent/US9651286B2/en
[83] H. Bessho *et al.*, "Thermal energy storage member and storage container using the same, and refrigerator using the same," U.S. Patent 10 823 477 B2, Nov. 3, 2020. [Online]. Available: https://patents.google.com/patent/US10823477B2/en
[84] Testo SE & Co., "Testo Saveris 2 – Fridge monitoring kit, Wi-Fi temperature data logger (0572 2103)," RS Components UK product page. [Online]. Available: https://uk.rs-online.com/web/p/data-loggers/1450238
[85] Danfoss, "Alsense Food Retail." [Online]. Available: https://www.danfoss.com/en/products/dcs/monitoring-and-services/alsense-food-retail
[86] CAREL Industries, "boss: HACCP certified supervision," Jan. 10, 2020. [Online]. Available: http://iot.carel.com/news-detail/-/asset_publisher/FWCUXAoY43Lv/content/boss-haccp-certified-supervision/10191
[87] Copeland, "Site Supervisor." [Online]. Available: https://www.copeland.com/en-gb/products/controls-monitoring-systems/facility-and-system-controls/site-supervisor
[88] Monnit Corp., "Cold chain temperature monitoring systems." [Online]. Available: https://www.monnit.com/temperature-monitoring/cold-chain
[89] Disruptive Technologies, "Cold storage monitoring solution." [Online]. Available: https://www.disruptive-technologies.com/cold-storage-solution
<!-- REFERENCES:END -->
