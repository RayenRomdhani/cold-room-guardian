# Cold-Room Guardian firmware (ESP32, Wokwi)

`cold_room_guardian/cold_room_guardian.ino` is based on the team's Wokwi sketch
(https://wokwi.com/projects/481942461544158209). The pins, the event rules and the serial CSV come
from that sketch. This version adds:

- a 4th DS18B20 for the ambient air outside the room (`T_out`),
- WiFi, MQTT and NTP time, following `docs/interfaces.md` v1.2,
- a TWIN mode that runs the firmware against the digital twin (software in the loop),
- a staggered-restart relay output.

All constants are `#define`s at the top of the sketch. Each one names its source, or is marked
ASSUMPTION or choice. The sketch holds no secrets. `Wokwi-GUEST` is the public Wokwi simulator
network (empty password), and the broker is the public demo broker of the contract.

**Status: compiled and run in Wokwi (30 Nov 2026), REAL mode.** See "Wokwi run, 30 Nov" below
for what was checked and what is still open.

## Files

| File | Content |
|---|---|
| `cold_room_guardian/cold_room_guardian.ino` | the sketch (paste it as `sketch.ino` in Wokwi) |
| `diagram.json` | Wokwi circuit: ESP32 DevKitC v4, 4 × DS18B20 + 4.7 kΩ, 2 slide switches, potentiometer, LED + 220 Ω |
| `libraries.txt` | Wokwi library list: OneWire, DallasTemperature, PubSubClient, ArduinoJson (pinned v7) |

## Pins

| Signal | GPIO | Wokwi part | Real hardware | Source |
|---|---|---|---|---|
| 1-Wire bus, 4 × DS18B20 | 4 | `t_room`, `t_evap`, `t_cond`, `t_out` + 4.7 kΩ pull-up to 3V3 | DS18B20 probes, 4.7 kΩ pull-up | team's sketch (3 probes); 4th probe added (ambient) |
| Door, 1 = open | 15 | slide switch `sw_door` | reed switch to GND (internal pull-up) | team's sketch |
| Mains present, 1 = 230 V | 16 | slide switch `sw_mains` | divider from a 5 V charger (below) | team's sketch |
| Compressor current | 34 (ADC1) | potentiometer `pot_current`, 0-3.3 V read as 0-5 A | SCT-013 on a mid-rail bias | team's sketch |
| Compressor-enable relay | 26 | green LED `led_relay` + 220 Ω | relay driver for the contactor coil | choice (free GPIO) |

Probe roles: if `PROBE_ADDR` is all zero, the probes are sorted by ascending serial number and
used as room, evaporator, condenser, ambient. In `diagram.json` they have `deviceID` 1 to 4 in that
order. The addresses are printed at boot. On real hardware, paste them into `PROBE_ADDR` in the
order room, evap, cond, out. A missing 4th probe just leaves `T_out` out.

## Behaviour

- One row every 10 s, on serial (CSV) and on `{prefix}/guardian/data`. In REAL mode a door or
  mains change writes a row at once. Every event also goes to `{prefix}/guardian/events`.
- Serial CSV header: `timestamp,T_room,T_evap,T_cond,door_open,current_A,compressor_on,mains_ok,event,T_out`.
  This is the contract header plus `T_out` at the end. Lines starting with `#` are log lines.
- `timestamp` is ISO 8601 local time (Tunisia, UTC+1) once NTP has synced. Before that it is
  seconds since boot, as the contract allows. In TWIN mode it is the twin's `t`.
- Events, the same rules in both modes:
  - `power_cut` and `power_back`: mains edges.
  - `door_open`: the door opens.
  - `door_alarm`: the door stays open more than 120 s.
  - `no_cooling`: mains on, compressor off (current ≤ 0.5 A) and T_room > 3 + 2 °C for 600 s.
    The set point is 3 °C (`ROOM.T_set`, thermostat band 2-4 °C); the 4 °C in the team's sketch
    is the upper edge of that band.
- Defrost and `no_cooling`: this mirrors `coldroom.alerts`. A defrost-like state (T_evap more
  than 1 °C above T_room) is excused for at most 30 min (`AlertConfig.defrost_max_min` = 20 min
  defrost + 10 min drip time, both ASSUMPTIONS). A normal defrost raises no alarm. A heater stuck
  on still raises `no_cooling` (excused for 30 min, then 10 more minutes).
- Staggered restart: the relay opens when the mains fail. After the mains return, it closes only
  when both of these hold:
  - `RESTART_DELAY_S = ROOM_INDEX × 60 s` have passed since the return (`RestartParams.delay_s`);
  - 180 s have passed since the relay opened (anti-short-cycle, `V2Params.min_off_s`).

  Boot counts as a mains return. The room thermostat still cycles the compressor; the relay only
  enables it.
- Network: the loop is non-blocking (millis). WiFi reconnects every 10 s. MQTT reconnects with a
  backoff that doubles from 1 s to 30 s. The only blocking call is the MQTT connect itself, bounded
  by a 5 s socket timeout. The MQTT client id is `crg-<ROOM_ID>-<8 random hex digits>`,
  generated once at boot with `esp_random()`. Every simulated Wokwi ESP32 has the same MAC, so a
  MAC-based id would collide on the public broker.
- REAL mode does one blocking DS18B20 conversion at boot, so the first frame has real readings.
  `guardian/data` is skipped (and the skip logged) while the room probe has never read
  successfully, so no -127 °C frame goes out.

## Modes

Set one `#define` at the top of the sketch:

- `SENSOR_MODE_REAL` (default): reads the DS18B20 probes, the switches and the current input.
  `CURRENT_INPUT_POT` (default, Wokwi) reads the potentiometer as 0-5 A. `CURRENT_INPUT_SCT013`
  computes the AC RMS over 200 ms for an SCT-013-005 (5 A gives 1 V).
- `SENSOR_MODE_TWIN`: ignores the local sensors and subscribes to `{prefix}/twin/sensors`. Each
  twin frame (one per simulated 10 s) runs the event rules and the relay on the twin's clock, and
  feeds the serial CSV. At speed 60 that is 6 frames per second, and the 120 s door alarm comes
  after 2 real seconds. `guardian/data` goes out at most once per second of real time
  (`TWIN_DATA_MIN_MS`, a design choice), but a frame that carries an event always goes out, and
  `guardian/events` is immediate. The Python analysis takes its sampling step from the data, so
  the coarser step (60 simulated s at speed 60) is fine.

### Run TWIN mode with the publisher

1. In the sketch, comment out `#define SENSOR_MODE_REAL` and uncomment `#define SENSOR_MODE_TWIN`.
   Start the simulation in Wokwi.
2. On a PC, from the repository root (`.env` gives `MQTT_HOST`, `MQTT_PORT`, `MQTT_PREFIX`):
   ```
   python scripts/twin_publisher.py --scenario power_cut --pcm 3 --speed 60 --onset-h 0.05 --cut-h 0.5
   ```
   - `--onset-h 0.05` starts the cut after 3 simulated minutes (3 s at speed 60). With the twin
     default (12 h) you wait 12 minutes.
   - `--cut-h 0.5` makes a 30-min cut (30 s), longer than the 10 min the Python `power_cut` alert
     waits before its safe-time forecast. Leave it out for the twin's default cut length.
   - `--twin v1` uses the v1 twin. The default is v2: product node, Tunis summer ambient, defrost.
   - `--dry-run` prints the JSON instead of publishing it.
3. Watch the Wokwi serial monitor. A `power_cut` row appears, then `power_back`. The relay LED
   comes back after the staggered delay.

## Real-hardware notes

- **SCT-013 bias:** a 2 × 10 kΩ divider from 3V3 to GND sets the mid-rail bias, with a 10 µF
  capacitor to GND. One clamp lead goes to the bias point, the other to GPIO34. Use the
  voltage-output version (SCT-013-005, built-in burden). Clamp it around **one** conductor of the
  compressor line, never around the whole cable. At 5 A rms the peak is 1.41 V above the 1.65 V
  bias, about 3.06 V. That is above the ESP32 ADC's calibrated range at 11 dB attenuation
  (about 0.15-2.45 V, i.e. ±0.80 V around the bias), so the reading is linear only up to about
  2.8 A rms. The twin's running current (about 2.2-2.4 A) stays inside it; start-up inrush is
  clipped, which is acceptable because only the running current and ON/OFF state are used.
  For a larger compressor use a clamp with a higher rating (e.g. SCT-013-010). Worked values:
  `circuit/README.md`.
- **Mains sense:** a certified 5 V USB charger plugged into the room's circuit, with a divider to
  GPIO16: 12 kΩ over 18 kΩ (E12 values) gives 5 × 18/30 = 3.0 V. No 230 V ever reaches the board.
  The ESP32 needs its own backup supply (power bank or battery) to report a power cut.
- **Door:** a reed switch between GPIO15 and GND; the internal pull-up makes an open door read 1.
  GPIO15 is a strapping pin. If it is held LOW at boot, the boot messages are hidden, nothing worse.
- **Relay:** drive the contactor-enable relay through a transistor or a relay module, never from
  the GPIO directly.
- **Safety:** a qualified electrician does any work inside the electrical panel or on the
  compressor circuit. The prototype is a monitor; it does not replace the room's own controls.

## Wokwi run, 30 Nov 2026

A new Wokwi ESP32 project was loaded with this sketch (the same code with its comments stripped,
to paste it faster), `diagram.json` and the four libraries (latest versions from the Wokwi library
manager), and started in REAL mode. Observed:

- the build succeeds (a first attempt without OneWire failed with `OneWire.h: No such file`, which
  is why `libraries.txt` lists it explicitly);
- boot log: `# 4 DS18B20 found on GPIO4`, then the addresses in the order `T_room`, `T_evap`,
  `T_cond`, `T_out` (deviceID 1-4 map to ROM serials ...01 to ...04, so the automatic order is
  right);
- `# MQTT connected` to broker.hivemq.com (one drop and automatic reconnect seen);
- first CSV row: `10,3.000,-8.000,37.000,1,0.000,0,1,,28.688`: seconds since boot (NTP not yet
  synced), the four probe values from `diagram.json` (28.7 °C read as 28.688, the DS18B20
  0.0625 °C step), `mains_ok` 1, and `door_open` 1 because `sw_door` starts on its 3V3 side.
  **Before a demo, flip `sw_door` once so the door reads closed.**
- The simulator ran at about 40-100 % of real time.

Screenshots: `docs/figures/wokwi_run.jpg` (30 Nov, boot) and `docs/figures/wokwi_sim_wide.png` (1 Dec: door closed, current 3.3 A, then a `power_cut` event). Steps 3-9 below (sliders, events, no_cooling, MQTT
payloads, TWIN mode) were not yet exercised.

## Manual check (Wokwi), remaining steps

1. Open https://wokwi.com/projects/481942461544158209 (or a copy). Replace `sketch.ino` with
   `cold_room_guardian/cold_room_guardian.ino`, `diagram.json` with `diagram.json`, and add
   `libraries.txt`. Start the simulation.
2. Serial monitor at boot:
   - `# 4 DS18B20 found on GPIO4`, then four address lines labelled `T_room`, `T_evap`, `T_cond`,
     `T_out`;
   - the CSV header ending in `,T_out`.
3. Click `t_room` and move its slider. Check that the `T_room` column follows. Repeat for the
   other three probes. If two roles are swapped, paste the printed addresses into `PROBE_ADDR`.
4. Set `sw_mains` so `mains_ok` reads 1 and `sw_door` so `door_open` reads 0. Turn `pot_current`
   above about 10 % (more than 0.5 A): `compressor_on` reads 1.
5. Flip `sw_door`: a `door_open` row appears at once. Leave it open more than 120 s:
   `door_alarm` appears.
6. Flip `sw_mains` to 0: `power_cut` at once, and the LED goes off. Flip it back: `power_back`.
   The LED comes back after max(60 s since the return, 180 s since the cut).
7. Set `t_room` to 6 °C (above 3 + 2), `t_evap` below `t_room` + 1, and `pot_current` to 0 with
   mains on. `no_cooling` appears after 600 s. Then set `t_evap` above `t_room` + 1 (heater-on
   state). `no_cooling` comes only after 30 + 10 min.
8. Network: `# MQTT connected` appears. From a PC, run
   `mosquitto_sub -h broker.hivemq.com -t 'coldroom/7ara/guardian/#' -v` and check the data and
   event JSON. Each payload should validate against `docs/schemas/data.json` / `event.json`.
9. TWIN mode as described above. Check that `guardian/data` arrives about once per second,
   while the CSV shows every twin frame.
10. Unverified details to confirm while doing the steps above (written without Wokwi access):
    - which side of each slide switch gives 1 (`sw_door`, `sw_mains`; pin 1 is wired to 3V3,
      pin 3 to GND);
    - how the `deviceID` attribute of `wokwi-ds18b20` maps to the ROM serial, i.e. whether
      deviceID 1-4 really gives the order room, evap, cond, out (step 3);
    - the ESP32 DevKitC v4 pin names used in `diagram.json` (`GND.1`, `GND.2`, `3V3`, numeric
      GPIOs). A wrong name shows as an unconnected wire;
    - that two Wokwi instances get different MQTT client ids (`esp_random()` in the simulator).

Screenshots: `docs/figures/wokwi_run.jpg` and `docs/figures/wokwi_sim_wide.png`.
