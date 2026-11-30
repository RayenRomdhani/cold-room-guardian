# Cold-Room Guardian — Interface contract (v1.4, 30 Nov 2026)

Versions: v1.1 adds optional alert fields, v1.2 (29 Nov) adds the optional ambient `T_out`, v1.4 (30 Nov) adds the `guardian/state` topic for the web view.

Who uses this: the dashboard + Telegram team (Streamlit), the firmware (ESP32 / Wokwi) and the
digital twin. If everyone sticks to this page, the pieces plug together without waiting on each other.

---

## 1. CSV format (files in `data/generated/`, firmware serial log, HACCP export)

```
timestamp,T_room,T_evap,T_cond,door_open,current_A,compressor_on,mains_ok,event
2026-11-26T12:00:10,3.412,-7.951,36.988,0,1.231,1,1,
2026-11-26T12:00:20,3.398,-7.960,37.004,0,1.188,1,1,
2026-11-26T12:00:30,3.401,-7.948,36.997,0,0.000,0,0,power_cut
```

| Column | Unit / values | Meaning |
|---|---|---|
| timestamp | ISO 8601 (`YYYY-MM-DDTHH:MM:SS`), or seconds since boot on the firmware serial log | time of the sample |
| T_room | °C | air temperature of the room (DS18B20 #1) |
| T_evap | °C | evaporator probe (DS18B20 #2) |
| T_cond | °C | condenser probe (DS18B20 #3) |
| door_open | 0 / 1 | reed switch, 1 = open |
| current_A | A | compressor current (SCT-013) |
| compressor_on | 0 / 1 | 1 if mains present and current > 0.5 A |
| mains_ok | 0 / 1 | 1 = 230 V present, 0 = power cut |
| event | empty, or one of `power_cut`, `power_back`, `door_open`, `door_alarm`, `no_cooling` | event raised at that sample (several joined with a pipe character) |
| T_out | °C, optional (v1.2) | ambient air outside the room (DS18B20 #4 on the same 1-Wire bus); empty if the probe is missing |

Simulated files may add columns at the end (`t_s`, `scenario`, `fault_active`, `T_out`, `T_prod_true`,
`T_pcm`, `melt_frac`, `P_el_W`). Readers must ignore columns they don't know.
The firmware serial log adds one column, `T_out`, after `event` (v1.2). The safe-time forecast needs
the ambient; a fixed 25 °C fallback is optimistic in a Tunis summer, so the design has a 4th probe.
Sampling: one row every 10 s; the firmware also writes a row immediately when an event happens.

Scenario files (names fixed): `normal.csv`, `fouled_condenser.csv`, `refrigerant_leak.csv`, `door_open.csv`,
`power_cut.csv`, `power_cut_no_pcm.csv`, `power_cut_pcm_3kg.csv`, `power_cut_pcm_6kg.csv`.
Until the twin regenerates them, `data/samples/` holds small files with the same columns to start coding
(`normal_6h.csv`, `door_open.csv`, `power_cut_pcm_3kg.csv`; see `data/samples/README.md`).

---

## 2. MQTT

Broker for the demo: `broker.hivemq.com:1883` (public; never publish personal data). Host, port and the
topic prefix come from `.env` (`MQTT_HOST`, `MQTT_PORT`, `MQTT_PREFIX`, default `coldroom/7ara`).
All payloads are JSON, UTF-8, QoS 0.

| Topic | Publisher → subscriber | Rate |
|---|---|---|
| `{prefix}/twin/sensors` | digital twin → ESP32 (twin mode) | every simulated 10 s |
| `{prefix}/guardian/data` | ESP32 → dashboard | every 10 s (twin mode: see 2.2) |
| `{prefix}/guardian/events` | ESP32 → dashboard, bot | when an event happens |
| `{prefix}/guardian/alerts` | analytics (Python) → dashboard, bot | when an alert is raised |
| `{prefix}/guardian/state` | analytics (Python) → web live view (v1.4) | at most 1/s, see 2.5 |
| `{prefix}/guardian/state/request` | web live view → analytics (v1.4) | any payload: send the 6 h history now |

All example numbers below are illustrative, not results. Schemas (JSON Schema draft 2020-12) are in
`docs/schemas/`, one example per message in `docs/examples/`; `tests/test_contract.py` checks that they agree.

### 2.1 `twin/sensors` (what the simulated sensors read)
Schema: [`schemas/sensors.json`](schemas/sensors.json), example: [`examples/sensors.json`](examples/sensors.json).
```json
{"t": "2026-11-26T12:00:10", "T_room": 3.41, "T_evap": -7.95, "T_cond": 36.99,
 "door_open": 0, "current_A": 1.23, "mains_ok": 1}
```
Optional (v1.2): `"T_out": 28.7`, the simulated ambient (°C). `scripts/twin_publisher.py` always sends it.

### 2.2 `guardian/data` (one CSV row as JSON)
Schema: [`schemas/data.json`](schemas/data.json), example: [`examples/data.json`](examples/data.json).
```json
{"room": "room-1", "timestamp": "2026-11-26T12:00:10", "T_room": 3.41, "T_evap": -7.95,
 "T_cond": 36.99, "door_open": 0, "current_A": 1.23, "compressor_on": 1, "mains_ok": 1, "event": ""}
```
Optional (v1.2): `"T_out"` (°C, ambient probe DS18B20 #4); left out when that probe is missing.
In twin mode the firmware copies the twin's `t` into `timestamp`, so the dashboard sees simulated
time. The event rules, the relay and the serial CSV run on every `twin/sensors` frame. `guardian/data`
goes out at most once per second of real time (`TWIN_DATA_MIN_MS` = 1000 ms, a design choice), so
at speed 60 the step is about 60 simulated seconds and not perfectly regular. A frame that carries
an event always goes out, and `guardian/events` stays immediate. Readers take the sampling step
from the data (`coldroom.io` uses the median step and splits at gaps longer than 5 times that
step), never from a fixed 10 s.

### 2.3 `guardian/events`
Schema: [`schemas/event.json`](schemas/event.json), example: [`examples/event.json`](examples/event.json).
```json
{"room": "room-1", "timestamp": "2026-11-26T12:00:30", "event": "power_cut", "T_room": 3.40}
```
`event` ∈ `power_cut`, `power_back`, `door_open`, `door_alarm` (door open > 2 min), `no_cooling`
(mains present, compressor off, T_room > setpoint + 2 °C for 10 min).

Note for the firmware `no_cooling` event: a timer defrost also stops the compressor for longer than
10 min (20 min in the twin), so the rule as written fires on every defrost. The Python alert
(`coldroom.alerts`) excuses rows where T_evap is more than 1 °C above T_room (heater on), but only
for up to 30 min per defrost (20 min defrost + 10 min drip time, both ASSUMPTIONS in
`AlertConfig`). After that a stuck heater still raises `no_cooling`. The firmware should do the same.

### 2.4 `guardian/alerts` — the alert record (also returned by the Python API)
Schema: [`schemas/alert.json`](schemas/alert.json). Examples: [`alert_power_cut.json`](examples/alert_power_cut.json),
[`alert_door_alarm.json`](examples/alert_door_alarm.json), [`alert_maintenance.json`](examples/alert_maintenance.json).
```json
{
  "id": "room-1-power_cut-2026-11-26T12:10:30",
  "type": "power_cut",
  "severity": "critical",
  "time": "2026-11-26T12:10:30",
  "room": "room-1",
  "value": 3.4,
  "unit": "°C",
  "safe_time_min": 162.0,
  "safe_time_lo_min": 140.0,
  "safe_time_hi_min": 181.0,
  "message": "Power cut detected at 12:00. Estimated safe time: 2 h 42 min (safe until 14:42). Keep the door closed.",
  "action": "Keep the door closed.",
  "air_safe_time_min": 95.0,
  "cut_start": "2026-11-26T12:00:30"
}
```
(Numbers in this example are illustrative only, not results.)

| Field | Type | Notes |
|---|---|---|
| id | string | unique; use it for de-duplication |
| type | `door_alarm`, `power_cut`, `power_back`, `safe_time_low`, `maintenance_fouled_condenser`, `maintenance_refrigerant_leak`, `no_cooling` | |
| severity | `info`, `warning`, `critical` | green / orange / red on the dashboard |
| time | ISO 8601 | |
| value, unit | number or null, string | the key value shown in the message |
| safe_time_min / _lo_min / _hi_min | number or null | only for `power_cut` and `safe_time_low`: estimate and uncertainty band, in **minutes from `cut_start`** (not from `time`). It is the **food** safe time (product reaches 8 °C) when a product forecast is available, else the air safe time |
| message | string | plain language, ready to send as is (wording from the Group 4 brief). The power_cut message also gives the clock time, "safe until HH:MM" (rounded down) |
| action | string | the one thing the owner should do |
| air_safe_time_min | number or null | optional (added in v1.1): minutes from `cut_start` until the room **air** reaches 8 °C. It equals `safe_time_min` when there is no product forecast |
| cut_start | string or null | optional (added in v1.1): ISO time of the start of the cut, for `power_cut`, `safe_time_low` and `power_back`; null otherwise |
| pcm_kg | number | optional (added in v1.3, alert engine): ice (PCM) load in kg the safe time was computed for; readers use it to pick the tested range (0, 3 or 6 kg) |

Timing of `power_cut`: the alert is emitted once, `window_min` (10 min) after the start of the cut,
when the safe-time forecast exists. It is computed from the data up to that instant only, so its
`id` is stable when the analysis is re-run on a growing log. Before that, the immediate notice is the
firmware `guardian/events` `power_cut` event. If the power returns within those 10 min, no
`power_cut` alert is emitted; the `power_back` alert reports the cut. `safe_time_low` fires when the
time left (`safe_time_min` − minutes since `cut_start`) falls below 30 min (ASSUMPTION) while the cut
lasts.

Firmware frames whose `timestamp` is seconds since boot: unless `alerts_for(..., boot_time=...)` is
given, `time`, `cut_start` and `id` hold seconds since boot as text (e.g. `"43810"`), not ISO 8601.

Severity per type: `power_cut`, `no_cooling`, `safe_time_low` → critical; `door_alarm`, `maintenance_*` →
warning; `power_back` → info.

De-duplication rule (bot and dashboard): do not send the same `type` for the same `room` again until the
situation changed (a different type was raised for that room, e.g. `power_back` after `power_cut`) or
15 minutes (900 s) have passed. An alert whose `id` was already received is always dropped first:
re-running the analysis on a growing log returns the earlier alerts again with the same ids. The
Python helper `coldroom.alerts.Deduplicator` implements both rules.

### 2.5 `guardian/state` — derived state for the web live view (added in v1.4)
Schema: [`schemas/state.json`](schemas/state.json), example: [`examples/state.json`](examples/state.json).

The web view (`dashboard/web/`) does no analysis. The alert engine (`dashboard/alert_engine.py`,
builder in `dashboard/web_state.py`) publishes the state of the room after a step that received a
new frame, **at most once per second**, and every 5 s while nothing arrives. QoS 0, not retained.

| Field | Notes |
|---|---|
| v | message version, `1` |
| timestamp, room, room_name | time of the last reading (data clock, ISO 8601, null before the first one); `room-1` and `Room 1` |
| source | `esp32`, `twin`, `replay` (serve.py) or `none` |
| status | `normal`, `warning`, `alarm` (power cut, food above 8 °C, no cooling) or `stale` |
| stale_reason | `no_data` (nothing received yet), `no_frame` (no frame for more than 20 s, a design choice), else null |
| headline, detail | plain sentences for the owner, e.g. "Food is safe." / "Air 3.3 °C, cooling normally." |
| age_s | real seconds since the engine received the last frame |
| readings | `T_room`, `T_food` (virtual food probe), `T_evap`, `T_cond`, `T_out` (null without the ambient probe), `door_open`, `door_open_min`, `mains_ok`, `compressor_on`, `current_A` |
| cut | null while the mains are on. Else `state` (`estimating` during the 10 min window, `active`, `no_estimate`), `basis` (`food` or `air`), `cut_start`, `ready_at`, `safe_until` (headline: lower end of the tested range, else the forecast), `expected` (the forecast), `lo_until`, `hi_until`, the same in minutes from `cut_start` (`safe_until_min`, `expected_min`, `lo_min`, `hi_min`, `elapsed_min`), `minutes_left`, `coverage` (e.g. "Covered 15 of 16 test cuts.") or the amber `history_warning` that replaces it, `ambient_warning` (no ambient probe), `pcm_kg`, `message` |
| alerts | the last 10 alert records, newest first: `id`, `time`, `type`, `severity`, `message` and a short owner line `summary` |
| history | null, or the last 6 h averaged per minute: `t0`, `step_s` (60), `t` (seconds from `t0`), `air`, `food`, `mains`. Sent every 30 s and in the next state after any message on `{prefix}/guardian/state/request` (the page sends `{}` there when it connects) |

`limits` (optional, additive) gives the room's own `band_lo`, `band_hi` (thermostat target,
°C) and `limit` (food limit, 8 °C), so the page draws them instead of fixed values.
`serve.py --replay` adds an optional `replay` object (`file`, `speed`, `ended`). Readers must ignore
fields they do not know.

---

## 3. Python API for the Streamlit app (package `coldroom`, install with `pip install -e .`)

| Call | Returns |
|---|---|
| `coldroom.io.read_common(path)` | DataFrame in the CSV format above (timestamp parsed) |
| `coldroom.twin.simulate(scenario, pcm_kg=0.0, seed=1)` | DataFrame of a full simulated scenario |
| `coldroom.twin.stream(scenario, pcm_kg=0.0, speed=60.0)` | generator of row dicts, paced for a live demo (speed 60 = 1 simulated minute per second) |
| `coldroom.alerts.alerts_for(df)` | list of alert records (§2.4) for a DataFrame; optional `detections`, `forecaster` (default: air safe time; `coldroom.alerts.with_product(...)` for the food safe time), `room`, `boot_time` |
| `coldroom.alerts.Deduplicator(min_interval_s=900).filter(alerts)` | alerts that should actually be sent |
| `coldroom.safetime.forecast(df, t_cut_s, m_ice, tau_info, cfg)` | dict with `Mc_min` (conservative safe time), `M2_lo_min`, `M2_hi_min` |
| `coldroom.haccp.daily_log(df, alerts=None)` | DataFrame per day: T min/max/mean, door openings (count, minutes), power cuts (count, minutes), alerts count (pass the alerts sent, i.e. the `Deduplicator` output) |

Until these exist (being built now), code against the CSV files and the JSON examples above; the names
will not change.

## 4. Secrets
`TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, MQTT user/password go in `.env` only (copy `.env.example`), loaded
with `python-dotenv`. Never in code, never on GitHub, never on the public broker.
