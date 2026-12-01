# Cold-Room Guardian: the 20 hardest jury questions

Short, honest answers for the 5-minute Q&A. Every number comes from `results/key_numbers.json`,
the `results/table_*.csv` files or `docs/report/report.md`; reference numbers [n] follow the report.
Rule for the whole Q&A: give the per-onset leak result (never a pooled rate), give false alarms with
their upper bound, and say "upper bound" with every energy or CO2 saving.

## Proof and validation

**1. Why simulation only?**
We had no access to a commercial walk-in room for months of seeded faults, so we built a digital twin
that let us run 160 fault runs and 70 fault-free days, which a real room cannot give in a semester.
We tied the twin to the literature at two scales: its warming model fits 15 published curves, and its
parameters were checked against published walk-in and compressor values. The firmware itself runs in
Wokwi; a bench box and a pilot room are the next step.

**2. How do you know the twin is right?**
Three checks. The first-order warming model fits 15 published warming curves with RMSE 0.11-1.09 °C
without ice (up to 2.26 °C with ice); the team's original model reproduces its closed-form thermostat
cycle (ON time 36.2 min against 36.1 min in theory); the leak model is fitted to NIST undercharge
data [18]. Where it does not match we say so: the twin's running current, 2.16 A, is below the
published 2.76-3.37 A, and its air time to 8 °C after a power-off, 0.62 h, is below the 0.75-4.7 h
measured on small refrigerators [5], so on the air side the twin is, if anything, pessimistic.

**3. What about the refrigerant leak at night?**
That is our weakest result and we report it per onset: a leak starting at noon is caught within 36 h
in 19 of 20 runs (median 28.3 h, when about 18 % of capacity is lost), a leak starting at midnight in
0 of 20. At night the extra compressor duty stays inside the normal summer variability; with a 48 h
window the rules find 19/20 and 20/20 (sensitivity check, not our headline). A night-time leak
indicator is on the path to deployment.

**4. Is the forecast safe if it is optimistic?**
On average it is optimistic by 1.6 min (no ice), 3.4 min (3 kg) and 5.6 min (6 kg), so the owner
never sees the raw forecast as the headline: he sees the lower end of an error band fitted on
separate cuts. That band covered 15/16 cuts without ice and with 3 kg, but only 11/16 with 6 kg
(worst miss 10.4 min), below our 0.90 target, and we say so on the slide. Without the outside probe
the forecast is 30-51 min optimistic, so the page then shows a red warning.

**5. How many false alarms should an owner expect?**
None in 70 fresh normal days that were never used for tuning; the one-sided 95 % Poisson upper bound
is 0.30 per 7 days. Before the fault onsets of the campaign (120 normal days) the rules raised one
episode, upper bound 0.28 per 7 days. That is at most about one false alarm in three to four weeks,
in simulation.

**6. What exactly did Wokwi prove?**
In REAL mode the sketch compiled and booted, found its four DS18B20 probes in the right order,
connected to MQTT (with one drop and an automatic reconnect) and wrote a CSV row every 10 s. In the
recorded run of 1 Dec 2026 (the first part of `docs/pitch/demo.mp4`) flipping the inputs gave the
`door_open`, `power_back`, `door_alarm` and `power_cut` events, and the relay closed only after the
3 min anti-short-cycle delay. The twin-fed (TWIN) mode has not been run in Wokwi yet, and the
front-end voltages are hand calculations (0.97-2.33 V at 2.2-2.4 A), not measurements.

## Design choices

**7. Why not machine learning?**
A data-driven model needs labelled fault data, which no SME has. We kept an Isolation Forest as a
second opinion and compared it on the same runs: within 36 h it flagged 0/40 fouling, 0/40 door,
0/40 power-cut and 1/40 leak runs, while the rules caught 40/40 on the first three. The rules are on
cycle features (duty, ON/OFF time, pull-down, condenser temperature), run on an ESP32 and can be
explained to a technician.

**8. Why not a UPS?**
A UPS that keeps the compressor running must carry its inrush, about 6.7 times the running current,
and stored electricity costs 5 to more than 20 times as much per kWh as thermal storage [1]. Ice packs
need no electronics: in the twin 3 kg add 41 min and 6 kg add 81 min before the food reaches 8 °C.
A genset stays a complement for critical sites.

**9. Is 8 °C the right limit?**
8 °C matches the UK chill-holding rule [36], but it is above the EU limit for fresh meat (7 °C) [35]
and the US 5 °C rule [37], so we also report 4 °C as a sensitivity limit. At 4 °C the food takes 45,
55 and 70 min with 0, 3 and 6 kg of ice, and the forecast error is under a minute on average. The
limit is a setting; a dairy or a meat room would set its own.

**10. Why forecast the food and not the air?**
Because the legal and safety limit is on the food, and the air warms much faster: in the twin the air
passes 8 °C after 0.62 h, the food after 138 min. An air alarm would send the owner to open the door
or throw away stock that is still safe. The food temperature is a virtual probe (a lag of the air,
time constant 2.3 h, an assumption we will check with a food-simulant probe).

## Product and market

**11. What does the cost and BOM look like?**
ESP32 DevKitC, four DS18B20 probes, a reed switch, an SCT-013-005 current clamp, a USB charger as the
mains sense, a relay driver, a few resistors and a power bank (`docs/figures/bom.csv`). The project
brief prices the prototype at 100-150 TND; we have not itemised unit prices yet, so we use 150 TND,
the top of the range, in every payback figure.

**12. How does it differ from Testo or from the patents?**
Testo Saveris 2 and similar loggers record the air and alarm on thresholds; they do not see the
compressor and publish no food safe-time forecast. The closest patent, US 8,033,134 B2 [76], is a new
battery-backed refrigerator that displays the time before its compartment turns critical, with no
accuracy reported, and it has expired. We clamp onto an existing room, forecast the food, learn the
room from its own cycles, report a tested lower bound, and add fault rules, staggered restart and the
HACCP log in one box (this is not a freedom-to-operate opinion; [82] is listed active until 2030).

**13. Twenty-five months payback is long. Why buy it?**
That payback counts energy only and is a lower bound: the saving assumes a fouled condenser goes
unnoticed 90 days a year, so the payback is at least about 25 months (24.9-29.2 by tariff); with 180
unnoticed days it is 12-15 months, with 30 days 76-90 months. The real case is the food: one avoided
loss of stock worth 150 TND pays for the box. No published figure for food lost in Tunisian cold rooms
exists, so we do not turn that into a rate.

**14. What does the owner actually do with the alert?**
During a cut: keep the door closed, and if the "food safe until" time comes before the power is likely
back, move the most sensitive stock in time, not after the fact. After the cut: nothing, the cut and
its duration are already in the daily HACCP log. For a maintenance hint (fouled
condenser): call the technician to clean the condenser; it is a hint, not a diagnosis.

**15. How do you scale to many rooms?**
Each box publishes on its own room topic, and the restart delay is the room index times 60 s, so four
rooms on one supply restart one after another: in the twin the peak drops from 64.0 A to 23.2 A
(-64 %) and the recovery to 4 °C barely changes (2.08 h against 2.03 h). Synchronised defrosts still
cause a later 58.4 A peak, which falls to 22.4 A when the defrosts are offset by 30 min. The alert
engine is one Python process that can serve many rooms.

## Deployment risks

**16. What if the Wi-Fi or the internet is down?**
The firmware keeps sampling and writes every row to its serial CSV; Wi-Fi reconnects every 10 s and
MQTT with a backoff up to 30 s, so data flows again as soon as the network is back. Today rows sent
during an outage are not buffered for later upload, and the analytics run in a Python alert engine,
not on the ESP32. A deployment needs on-device buffering, the router on its own battery or a 4G link,
and the forecast moved onto the box or a local gateway; these are not built yet.

**17. How is the box itself powered during a cut?**
A 5 V power bank on the ESP32's 5V pin (BT1 in the schematic); the mains is sensed separately through
a USB charger on the room circuit and a 12k/18k divider, so no 230 V reaches the board. We have not
measured the runtime, so the battery must be sized for the longest cut to be reported, and the router
needs the same.

**18. Data privacy and security?**
The data are temperatures, door and current, no personal data; the Telegram token stays in a git-ignored
`.env` and the bot answers only the configured chat id. The demo uses the public HiveMQ broker with a
random private topic prefix, which hides the data but does not secure it: anyone who guesses the prefix
could read or publish. A deployment needs a private broker with TLS and per-device credentials.

**19. Calibration in a real room?**
The forecast learns the room's air time constant from its own compressor OFF phases (at least three,
about 2 h of history; 3.06 h on the twin), and uses the measured outside temperature and the declared
ice mass. What needs a real room is the error band: its margins must be refitted on measured cuts, and
the virtual food probe checked with a food-simulant probe. Fault thresholds are learned from normal
running only, so in a real room they would be relearned from that room's first days.

**20. Is it safe and legal to put a relay on the compressor? Is it a certified HACCP recorder?**
The relay only enables the existing contactor after a cut; the room thermostat and controller still
run the compressor, and the refrigerant circuit is not touched (EN 378 [70]). It must be installed by
a qualified electrician and wired so that a failed box cannot keep the compressor off. The device is
not certified to EN 12830 [64], so today it supports the HACCP record but cannot replace a certified
recorder; certification is the last step of our path.
