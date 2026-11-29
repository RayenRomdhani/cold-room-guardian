# Cold-Room Guardian — Interface contract (v1.0, 29 Nov 2026)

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

Simulated files may add columns at the end (`t_s`, `scenario`, `fault_active`, `T_out`, `T_prod_true`,
`T_pcm`, `melt_frac`, `P_el_W`). Readers must ignore columns they don't know.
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
| `{prefix}/guardian/data` | ESP32 → dashboard | every 10 s |
| `{prefix}/guardian/events` | ESP32 → dashboard, bot | when an event happens |
| `{prefix}/guardian/alerts` | analytics (Python) → dashboard, bot | when an alert is raised |

All example numbers below are illustrative, not results. Schemas (JSON Schema draft 2020-12) are in
`docs/schemas/`, one example per message in `docs/examples/`; `tests/test_contract.py` checks that they agree.

### 2.1 `twin/sensors` (what the simulated sensors read)
Schema: [`schemas/sensors.json`](schemas/sensors.json), example: [`examples/sensors.json`](examples/sensors.json).
```json
{"t": "2026-11-26T12:00:10", "T_room": 3.41, "T_evap": -7.95, "T_cond": 36.99,
 "door_open": 0, "current_A": 1.23, "mains_ok": 1}
```

### 2.2 `guardian/data` (one CSV row as JSON)
Schema: [`schemas/data.json`](schemas/data.json), example: [`examples/data.json`](examples/data.json).
```json
{"room": "room-1", "timestamp": "2026-11-26T12:00:10", "T_room": 3.41, "T_evap": -7.95,
 "T_cond": 36.99, "door_open": 0, "current_A": 1.23, "compressor_on": 1, "mains_ok": 1, "event": ""}
```

### 2.3 `guardian/events`
Schema: [`schemas/event.json`](schemas/event.json), example: [`examples/event.json`](examples/event.json).
```json
{"room": "room-1", "timestamp": "2026-11-26T12:00:30", "event": "power_cut", "T_room": 3.40}
```
`event` ∈ `power_cut`, `power_back`, `door_open`, `door_alarm` (door open > 2 min), `no_cooling`
(mains present, compressor off, T_room > setpoint + 2 °C for 10 min).

### 2.4 `guardian/alerts` — the alert record (also returned by the Python API)
Schema: [`schemas/alert.json`](schemas/alert.json). Examples: [`alert_power_cut.json`](examples/alert_power_cut.json),
[`alert_door_alarm.json`](examples/alert_door_alarm.json), [`alert_maintenance.json`](examples/alert_maintenance.json).
```json
{
  "id": "room-1-power_cut-2026-11-26T12:00:30",
  "type": "power_cut",
  "severity": "critical",
  "time": "2026-11-26T12:00:30",
  "room": "room-1",
  "value": 3.4,
  "unit": "°C",
  "safe_time_min": 162.0,
  "safe_time_lo_min": 140.0,
  "safe_time_hi_min": 181.0,
  "message": "Power cut detected at 12:00. Estimated safe time: 2 h 42 min. Keep the door closed.",
  "action": "Keep the door closed."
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
| safe_time_min / _lo_min / _hi_min | number or null | only for power-cut alerts: estimate and uncertainty band |
| message | string | plain language, ready to send as is (wording from the Group 4 brief) |
| action | string | the one thing the owner should do |

Severity per type: `power_cut`, `no_cooling`, `safe_time_low` → critical; `door_alarm`, `maintenance_*` →
warning; `power_back` → info.

De-duplication rule (bot and dashboard): do not send the same `type` for the same `room` again until the
situation changed (a different type was raised for that room, e.g. `power_back` after `power_cut`) or
15 minutes (900 s) have passed. The Python helper `coldroom.alerts.Deduplicator` implements this.

---

## 3. Python API for the Streamlit app (package `coldroom`, install with `pip install -e .`)

| Call | Returns |
|---|---|
| `coldroom.io.read_common(path)` | DataFrame in the CSV format above (timestamp parsed) |
| `coldroom.twin.simulate(scenario, pcm_kg=0.0, seed=1)` | DataFrame of a full simulated scenario |
| `coldroom.twin.stream(scenario, pcm_kg=0.0, speed=60.0)` | generator of row dicts, paced for a live demo (speed 60 = 1 simulated minute per second) |
| `coldroom.alerts.alerts_for(df)` | list of alert records (§2.4) for a DataFrame |
| `coldroom.alerts.Deduplicator(min_interval_s=900).filter(alerts)` | alerts that should actually be sent |
| `coldroom.safetime.forecast(df, t_cut_s, m_ice, tau_info, cfg)` | dict with `Mc_min` (conservative safe time), `M2_lo_min`, `M2_hi_min` |
| `coldroom.haccp.daily_log(df, alerts=None)` | DataFrame per day: T min/max/mean, door openings (count, minutes), power cuts (count, minutes), alerts count |

Until these exist (being built now), code against the CSV files and the JSON examples above; the names
will not change.

## 4. Secrets
`TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, MQTT user/password go in `.env` only (copy `.env.example`), loaded
with `python-dotenv`. Never in code, never on GitHub, never on the public broker.
