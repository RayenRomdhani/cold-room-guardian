# Cold-Room Guardian: user manual

Team 7ARA YAGHORT · TSYP14 IEEE IAS Technical Challenge

This manual has three parts. Read the one that matches your role.

| Part | Reader | Covers |
|---|---|---|
| 1. For the owner | Runs the cold room | what the alerts mean, what to do |
| 2. For the installer | Fits the box in the room | parts, wiring, set-up |
| 3. For the demo operator | Shows the system live | start-up, demo, troubleshooting |

**Status of this project.** Cold-Room Guardian is a prototype. The results come from a digital twin of a small walk-in room in a Tunis summer, and the firmware was compiled and run in the Wokwi simulator. No physical box has been built. Every hardware section below is marked "prototype design, validated in simulation".

---

## 1. For the owner

### What the device does

Cold-Room Guardian watches your cold room all day and tells you, in time, when the food or the machine is at risk.

- It warns you during a power cut and shows how long the food stays safe.
- It spots a dirty condenser or a possible refrigerant leak early, before the food warms up.
- It sends alerts to your phone by Telegram and shows the room on a live web page.
- It keeps the HACCP temperature log for you, ready to download.
- It restarts the machines one at a time when the power comes back.

Nothing in the refrigeration circuit is changed. The box only watches. It does not replace the room's own controls.

### What each alert means and what to do

Each alert arrives as a Telegram message and appears in the alert feed on the live page. Red alerts are critical, orange ones are warnings, green ones are for information.

| Alert (type) | Colour | What it means | What to do |
|---|---|---|---|
| Power cut (`power_cut`) | Red | "Power cut detected at [time]. Estimated safe time: [duration] (safe until [time]). Keep the door closed." The message arrives about 10 minutes after the cut starts, when the forecast is ready. If it cannot estimate yet it says "Safe time cannot be estimated yet." | Keep the door closed. Plan to act before the "safe until" time. |
| Safe time low (`safe_time_low`) | Red | "Warning: about [N] minutes of safe time left." It is sent when 30 minutes or less of safe time remain during a cut. | Move the most sensitive products to another cold storage if possible. |
| No cooling (`no_cooling`) | Red | "Urgent: power is present but the compressor is not cooling. Temperature rising." | Contact a technician. |
| Door alarm (`door_alarm`) | Orange | "Warning: cold room door open for [N] minutes. Current temperature: [T] °C." It is raised when the door stays open more than 120 seconds. | Close the door. |
| Dirty condenser (`maintenance_fouled_condenser`) | Orange | "Maintenance alert: the compressor is running longer than normal. Possible dirty condenser." | Clean the condenser coil. |
| Possible refrigerant leak (`maintenance_refrigerant_leak`) | Orange | "Maintenance alert: the cold room is cooling more slowly than normal. Possible refrigerant leak." | Contact a technician. |
| Power back (`power_back`) | Green | "Power is back at [time] after [N] min without power. Restarting equipment step by step. Highest air temperature: [T] °C." | Check that the room temperature goes back down. |

The same alert is not repeated for the same room until 15 minutes have passed or the situation has changed.

The two maintenance alerts are hints, not diagnoses. In the simulated tests a dirty condenser was found in every run (40/40). A refrigerant leak was found in 19/20 runs when it started at noon, but in 0/20 when it started at midnight (20/20 within 48 h). A technician should confirm either one.

### Reading the live view

Open the dashboard page in a browser. From top to bottom:

- **Status banner.** Green "Normal" when all is well. Red, for example "Fault: Power cut, since 02:30", when something needs action.
- **Tiles and chart.** Room air temperature, the estimated food temperature, the compressor ON/OFF state, the door and the mains (it shows CUT during a power cut). A shaded band on the chart marks the power cut. The chart has a line at the 8 °C food limit.
- **Countdown box.** During a power cut it shows "Food safe until HH:MM", the time left, and a range with the number of test cuts that range covered (15 of 16 in the tests without ice packs).
- **Alert feed and recent events.** The latest alerts and the immediate events from the box, such as a power cut notice.
- **HACCP daily log.** At the bottom of the page.

Why the countdown is about the food, not the air: during a cut the room air passes 8 °C well before the food does, because the food warms more slowly. The food temperature shown is an estimate calculated from the air, not a probe in the food.

On Telegram, send `/status` to the bot at any time. It answers with the room air temperature, the estimated food temperature, the outside temperature and the "Food safe until" time.

### Downloading the HACCP log

1. Scroll to the bottom of the dashboard page, to "HACCP daily log".
2. Check that the table shows one row per day: lowest, highest and mean temperature, door openings, power cuts with their minutes, and alerts sent.
3. Press **Download**. You get a CSV file that opens in Excel or any spreadsheet.

### During a power cut

1. **Keep the door closed.** Every opening lets warm air in and shortens the safe time.
2. Read the "safe until" time in the Telegram message or on the countdown box. Plan to have the food moved or the power back before that time. The time shown is the safe end of a tested range, so it is the one to plan for.
3. If you have ice packs in the room, they help. In the simulation the food reached 8 °C after about 138 minutes without ice, and after about 219 minutes with 6 kg of ice packs. These are simulated values for a small walk-in room, not a guarantee for your room.
4. When you receive "Safe time low", move the most sensitive products to other cold storage if you can.
5. When the power returns, do not restart anything by hand. The box restarts the machines one by one. Then check that the temperature goes back down.

The box keeps reporting during a cut only because it has its own backup supply (see the installer part).

---

## 2. For the installer

**Prototype design, validated in simulation.** This part describes the hardware as designed. The wiring and values were checked in the Wokwi simulator (the ESP32 firmware, the probes, the switches and the network link) and by hand calculation of the analog front end. The analog circuit file has not yet been opened in the CircuitJS simulator. No box has been built or tested on a real cold room.

**Safety.** Refrigeration work and electrical work must be done by qualified people. Do not open the electrical panel or touch the compressor circuit unless you are qualified to. No part of this design connects 230 V to the board. The box is a monitor and does not replace the room's own controls. The relay output must drive the contactor through a transistor or a relay module, never straight from the GPIO pin.

### Parts list

From `docs/figures/bom.csv`. No unit prices are recorded yet.

| Ref | Part | Value | Qty | Purpose |
|---|---|---|---|---|
| U1 | ESP32 DevKitC v4 | development board | 1 | Reads the sensors, runs the event rules, WiFi and MQTT |
| U2 to U5 | DS18B20 temperature probe | 1-Wire digital sensor | 4 | Room air, evaporator, condenser, ambient (outside air), all on GPIO4 |
| R1 | Resistor | 4.7 kΩ | 1 | 1-Wire pull-up from GPIO4 to 3V3 |
| SW1 | Reed switch with magnet | closed by the magnet | 1 | Door contact from GPIO15 to GND |
| PS1 | USB charger on the room circuit | 5 V | 1 | Mains-present sense |
| R2 | Resistor | 12 kΩ | 1 | Mains divider, top |
| R3 | Resistor | 18 kΩ | 1 | Mains divider, bottom |
| CT1 | SCT-013-005 current clamp | 5 A rms gives 1 V rms | 1 | Compressor current on GPIO34 |
| R4, R5 | Resistor | 10 kΩ | 2 | Mid-rail bias divider, 3V3 to GND (1.65 V) |
| C1 | Capacitor | 10 µF | 1 | Bias point to GND |
| R6 | Resistor | 220 Ω | 1 | LED series resistor on GPIO26 |
| D1 | LED, green | | 1 | Relay-enable indicator |
| J1 | Relay driver input | transistor or relay module | 1 | Compressor contactor enable from GPIO26 |
| BT1 | Power bank or battery | 5 V USB | 1 | Backup supply for the ESP32 during a power cut |

### Wiring

The schematic is `docs/figures/schematic.png`. Pins from `firmware/README.md`:

| Signal | GPIO | Real hardware |
|---|---|---|
| 1-Wire bus, 4 probes | 4 | DS18B20 probes in parallel, 4.7 kΩ pull-up to 3V3 |
| Door, 1 = open | 15 | Reed switch to GND, internal pull-up |
| Mains present, 1 = 230 V | 16 | Divider from the 5 V charger |
| Compressor current | 34 (ADC1) | SCT-013-005 on a mid-rail bias |
| Compressor-enable relay | 26 | Relay driver for the contactor coil, with the LED and 220 Ω |

Details:

- **Probes.** All four share the one bus. Each has DQ on GPIO4, VDD on 3V3 and GND on ground.
- **Door.** Fit the magnet on the door and the reed switch on the frame so that the contact is closed when the door is closed. An open door then reads 1. GPIO15 is a strapping pin: if it is held low at boot, the boot messages are hidden, nothing worse.
- **Current clamp.** Build the bias with two 10 kΩ resistors from 3V3 to GND and 10 µF to GND (1.65 V). One clamp lead goes to the bias point, the other to GPIO34.
- **Mains sense.** The 5 V charger feeds a divider of 12 kΩ over 18 kΩ, giving 5 × 18 / 30 = 3.0 V on GPIO16 when the mains is present and 0 V during a cut.
- **Relay.** GPIO26 drives the relay driver input J1 and the LED.

### Probe placement

All four are DS18B20 probes. The roles are fixed by the firmware: room, evaporator, condenser, ambient.

| Probe | Where it goes |
|---|---|
| Room air (T_room) | Inside the room, in the air, away from the evaporator outlet and the door. |
| Evaporator (T_evap) | On the evaporator coil, held in good thermal contact. |
| Condenser (T_cond) | On the condenser coil, held in good thermal contact. |
| Outside air (T_out) | Outside the room, in the air, out of direct sun and away from the condenser exhaust. |

The repo gives no distances or fixing method, so follow the site conditions and the installer's judgement. Without the outside probe, the forecast assumes 25 °C outside and the dashboard shows a red warning, because the forecast was then optimistic in the tests (mean error of 30 to 51 minutes). Fit all four.

### Current clamp: one conductor only

Clamp the SCT-013-005 around one conductor of the compressor supply, never around the whole cable. A clamp around both conductors reads zero because the currents cancel. Use the voltage-output version, which has the burden built in.

The reading is linear only up to about 2.8 A rms because of the ESP32 input range. The simulated running current is about 2.2 to 2.4 A, which is inside it. Start-up surge is clipped, which is acceptable because only the running current and the ON/OFF state are used. For a larger compressor use a clamp with a higher rating, for example the SCT-013-010.

### Mains sense

Use a certified 5 V USB charger plugged into the room's circuit, followed by the divider above. No 230 V ever reaches the board. Do not replace the charger with a home-made supply.

### Backup power

The ESP32 needs its own backup supply, a 5 V power bank or battery on the 5V/VIN pin, otherwise it cannot report a power cut. The repo does not give a runtime for the backup, so size it for the longest cut you want to report.

### Flashing the firmware

1. Install the libraries OneWire, DallasTemperature, PubSubClient and ArduinoJson (version 7), as listed in `firmware/libraries.txt`.
2. Open `firmware/cold_room_guardian/cold_room_guardian.ino`. Keep `SENSOR_MODE_REAL` defined (the default). For the real current clamp, select `CURRENT_INPUT_SCT013` instead of the potentiometer input.
3. Set `MQTT_PREFIX` to your private prefix (next section). Set the WiFi name and password for the site: the sketch holds `Wokwi-GUEST` for the simulator only.
4. On first boot, the serial monitor prints the addresses of the four probes. If the roles come out swapped, paste the addresses into `PROBE_ADDR` in the order room, evaporator, condenser, outside.
5. Flash the board and open the serial monitor.

The firmware was compiled and run in Wokwi, in REAL mode: it found the four probes, connected to MQTT and logged its first readings. The event rules and the real-hardware inputs have not been exercised on a physical board.

### Setting `.env`

On the computer that runs the software, copy `.env.example` to `.env`, then:

1. **Private MQTT prefix.** The demo broker is public: anyone who knows the prefix can read the data and publish fake alerts. Generate a random prefix:

   ```
   python -c "import secrets; print('coldroom/7ara-' + secrets.token_hex(4))"
   ```

   Put the printed value after `MQTT_PREFIX=`, for example `MQTT_PREFIX=coldroom/7ara-3f9c1a2b`. Use the same value in the firmware.
2. **Telegram token.** In Telegram open **@BotFather**, send `/newbot`, give a name and a username ending in `bot`. BotFather replies with a token. Treat it like a password. Paste it after `TELEGRAM_TOKEN=`, with no spaces.
3. **Telegram chat id.** On the owner's phone open the new bot and press **Start**. On the computer run `python dashboard/telegram_bot.py --chat-id`, and put the number it prints after `TELEGRAM_CHAT_ID=`.
4. **Check.** Run `python dashboard/telegram_bot.py --test`. The phone receives "Cold-Room Guardian: test message, the bot is working."

`.env` is excluded from version control. Never share it. The bot answers only the chat whose id is in `.env`.

### First-boot checks

1. The serial monitor shows `# 4 DS18B20 found on GPIO4`, then four addresses labelled room, evaporator, condenser, outside, and a CSV header ending in `T_out`.
2. `# MQTT connected` appears.
3. Warm each probe by hand in turn and check that the matching column moves.
4. Close the door: `door_open` reads 0. Open it: a `door_open` row appears at once.
5. With the compressor running, `compressor_on` reads 1 (current above 0.5 A).
6. Unplug the charger: `power_cut` appears at once and the relay LED goes out. Plug it back: `power_back` appears, and the relay closes only after the restart delay.
7. The dashboard shows the readings and the subtitle "source: ESP32".

---

## 3. For the demo operator

All commands are run from the project root, in the virtual environment (`.venv\Scripts\activate` on Windows). `.env` must hold the private `MQTT_PREFIX` and, for Telegram, the token and chat id.

### Starting the services

Start the listeners before the publisher, because a listener that joins late misses the history the forecast learns from.

```
streamlit run dashboard/app.py                                      # dashboard (opens the browser)
python dashboard/alert_engine.py --pcm 0 --no-maintenance           # alerts to guardian/alerts
python dashboard/telegram_bot.py --pcm 0                            # alerts to Telegram, /status
python scripts/twin_publisher.py --scenario power_cut --pcm 0 --onset-h 2.5 --cut-h 1 --hours 6 --speed 60
```

`--pcm` is the kilograms of ice packs in the room. Give the same value to the engine, the bot and the dashboard sidebar. For the pitch use `--pcm 0`.

### Before going on stage (10 minutes before)

1. Laptop on the projector, phone with Telegram visible, internet on.
2. Terminal 1: `streamlit run dashboard/app.py`. Open the page now. Leave the sidebar on **Live (MQTT)**, ice packs **0**, alerts **from the alert engine**, and press F11.
3. Terminal 2: the alert engine. Terminal 3: the Telegram bot. Send `/status` from the phone. The reply "no reading received yet" proves the bot works.
4. Optional: start the Wokwi ESP32 simulation in TWIN mode (set `SENSOR_MODE_TWIN` in the sketch). Flip `sw_door` once so the door reads closed.
5. In the sidebar press **Clear live data**, so the page starts empty.

### Live demo steps

The pitch clock below assumes `--speed 60`, one simulated minute per second.

| Pitch time | What to do | What the judges see |
|---|---|---|
| 0:00 | Terminal 4: start the publisher command above | Green banner **Normal**, temperatures moving, compressor cycling |
| about 2:30 | Nothing to click | The twin cuts the mains (simulated 02:30). Red banner, mains tile shows CUT, shaded band on the chart |
| about 2:40 | Watch the phone | Countdown "Food safe until HH:MM", with its range, and the Telegram power-cut message |
| about 3:00 | Send `/status` | The bot replies with room air, estimated food temperature, outside temperature and safe time |
| about 3:00 to 3:30 | Point at the chart | Room air passes the 8 °C line while the estimated food stays far below it |
| about 3:30 | Nothing to click | Power returns (simulated 03:30). Banner **Power back**, the same message on Telegram |
| after | Scroll down, press **Download** | The HACCP daily log, one row per day |

With `--speed 120` every delay is halved. Use that only without the ESP32.

### Replay fallback

If the network fails, open `http://localhost:8501/?source=replay`, or choose **Replay** in the sidebar. Select the recording "Power cut (file power_cut.csv)", start at hour 11.5, speed x300, and press Play. The cut comes after 6 seconds and the countdown 2 seconds later. There is no Telegram in this mode. The ice-pack cases are shown in Replay with `pcm_3kg.csv` and `pcm_6kg.csv`.

### Troubleshooting

| Problem | What to check |
|---|---|
| Broker unreachable. The page shows, after 10 seconds, "Broker ... not reachable: switch to Replay (sidebar)". | Check the internet and the `MQTT_HOST` and `MQTT_PORT` in `.env` (`broker.hivemq.com`, 1883 by default). Switch to Replay. |
| No data on the page | The publisher is not running, or the prefix differs between programs. All four programs and the firmware must use the same `MQTT_PREFIX`. Start the engine, bot and dashboard before the publisher. Press **Clear live data** and restart the publisher. A first start in Live can take about 15 seconds to show data. |
| The countdown stays on "Estimating the safe time..." | The forecast needs history before the cut. With `--pcm 0` start the cut at `--onset-h 2.5`. Without enough history there is no estimate. |
| Telegram not sending | Without `TELEGRAM_TOKEN` in `.env`, or with `--dry-run`, the bot only prints the messages. Run `python dashboard/telegram_bot.py --test`. If the chat id is missing, run `--chat-id` again after sending the bot a message. Make sure the bot is running with the same `--pcm` as the engine. The bot ignores any chat other than the one in `.env`. |
| Duplicate or missing alerts | The engine and the bot remove duplicates. If the engine is not running, start the bot with `--source data`, or set the dashboard sidebar alerts to "computed here". |
| Amber line "Range tested after 12 h or more of normal running..." | The run is shorter than the tests. Plan for a shorter time, or use `--onset-h 12`. |
| Red warning on the countdown | The ambient probe is missing, so 25 °C outside is assumed. |

To check the software, run `python -m pytest`.

---

*Cold-Room Guardian, Team 7ARA YAGHORT, TSYP14 IEEE IAS Technical Challenge, November 2026.*
