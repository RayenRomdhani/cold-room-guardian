# Cold-Room Guardian: dashboard and Telegram bot

What the owner sees: a web page showing the cold room at a glance, and a Telegram bot that
sends alerts to their phone. Both follow the message formats in `docs/interfaces.md`.

| File | Role |
|---|---|
| `app.py` | Streamlit dashboard: LIVE (MQTT) or REPLAY (CSV file or a twin run) |
| `alert_engine.py` | reads `guardian/data` (or `twin/sensors`), computes the alerts and publishes them on `guardian/alerts` |
| `telegram_bot.py` | sends each alert to the owner's Telegram chat and answers `/status` |
| `state.py` | pure helpers: thread-safe message buffer, KPIs, countdown, status banner (tested) |
| `analysis.py` | `alerts_for` with the food safe time (virtual probe) and the maintenance rules |
| `mqtt_feed.py` | background MQTT subscriber shared by the three programs |

How the pieces connect:

```
twin_publisher.py --twin/sensors--> ESP32 (Wokwi, optional) --guardian/data--> alert_engine.py --guardian/alerts--> dashboard + bot
                  \______________ (no ESP32: twin/sensors is read directly) ___/
```

The alerts on `guardian/alerts` are the single source of truth: the dashboard and the bot both
show those records. The dashboard also computes the same alerts itself, so it still works when the
engine is not running. Duplicates are removed by id and by the de-duplication rule in
`docs/interfaces.md` 2.4.

## 1. Run it

All commands are run from the project root, in the project's virtual environment
(`.venv\Scripts\activate` on Windows). Copy `.env.example` to `.env` first. The MQTT broker and
topic prefix are read from `.env` (default `broker.hivemq.com`, `coldroom/7ara`).

```
streamlit run dashboard/app.py                                      # dashboard (opens the browser)
python dashboard/alert_engine.py --pcm 0                            # alerts -> guardian/alerts
python dashboard/telegram_bot.py                                    # alerts -> Telegram, /status
python scripts/twin_publisher.py --scenario power_cut --pcm 0 --onset-h 2.5 --cut-h 1 --hours 6 --speed 60
```

- With no `TELEGRAM_TOKEN` in `.env` (or with `--dry-run`), the bot only prints the messages it
  would send. The token is never printed.
- `telegram_bot.py --source data` computes the alerts itself instead of reading the engine's.
  Use this only when the engine is not running.
- In the dashboard sidebar, **Replay** plays a CSV file from `data/generated/` or `data/samples/`,
  or a fresh digital-twin run, at a speed you choose (`x60` = one simulated minute per second).
  "Ice packs (PCM), kg" must match the room: the files `pcm_3kg` and `pcm_6kg` set it themselves.
- The HACCP daily log at the bottom of the page has a **Download** button (CSV).
- Tests: `python -m pytest tests/test_dashboard.py`.

**Why `--onset-h 2.5`.** The safe-time forecast learns how fast the room warms from the compressor
OFF cycles *before* the cut (at least 3 of them). With no ice packs the twin needs about 2 h of
history for that; 2.5 h leaves a margin. With 3 kg of ice packs use `--onset-h 3`. With 6 kg, the
twin's OFF cycles were too few to learn from even after 3 h. In that case the alert says "Safe
time cannot be estimated yet", so do not use `--pcm 6` live. The 6 kg case works in REPLAY
(`pcm_6kg.csv`, 12 h of history). The clock shown is the simulated clock: a twin run starts at
00:00, so the cut appears at 02:30.

## 2. Live demo script (7-minute pitch)

**Before going on stage** (10 minutes before):

1. Laptop on the projector, phone with Telegram mirrored or held up to the camera, internet on.
2. Terminal 1: `streamlit run dashboard/app.py`. The first page load takes about 15 s. Leave the
   browser on the page, sidebar **Live (MQTT)**, ice packs **0**, and press F11 for full screen.
3. Terminal 2: `python dashboard/alert_engine.py --pcm 0`
4. Terminal 3: `python dashboard/telegram_bot.py`, then send `/status` from the phone. The bot
   replies "no reading received yet", which proves it works.
5. Optional: start the Wokwi ESP32 simulation in TWIN mode. The dashboard subtitle then shows
   "source: ESP32" instead of "digital twin (no ESP32)".
6. In the sidebar, press **Clear live data** so the page starts empty.

Start engine, bot and dashboard **before** the publisher: a listener that joins late misses the
history the forecast learns from.

**On stage** (the clock is the pitch time):

| Pitch time | Who / where | What to do | What the judges see |
|---|---|---|---|
| 0:00 | Terminal 4 | `python scripts/twin_publisher.py --scenario power_cut --pcm 0 --onset-h 2.5 --cut-h 1 --hours 6 --speed 60` | Green banner **Normal**, temperatures moving, the compressor turning ON/OFF on the chart while the speaker introduces the problem |
| ~2:30 | nothing to click | the twin cuts the mains (simulated 02:30) | Banner turns red: **Fault: Power cut, since 02:30**. Mains tile shows **CUT**, a shaded band appears on the chart, and the countdown box says "Estimating the safe time..." |
| ~2:40 | phone | wait | Countdown: **Food safe until HH:MM**, "x h y min left", with the likely range. **Telegram** buzzes: "Power cut detected at 02:30. Estimated safe time: ... Keep the door closed." |
| ~3:00 | phone | send `/status` | Bot replies: room air, estimated food temperature, outside temperature, "Food safe until ..." |
| ~3:00-3:30 | speaker | point at the chart | Room air (blue) climbs past the 8 °C line while the estimated food (purple) stays far below it, which is why the countdown is about the food |
| ~3:30 | nothing to click | power returns (simulated 03:30) | Banner **Power back**, countdown gone, compressor ON, alert feed shows "Power is back ... Maximum temperature reached ...". Telegram receives the same message |
| after | scroll down | show the **HACCP daily log** and click **Download** | One row per day: min/max/mean, door openings, power cuts with minutes, alerts sent |

The approximate times assume `--speed 60` (one simulated minute per second). If time is short,
`--speed 120` halves every delay. Use it only without the ESP32: in TWIN mode the firmware sends
at most one `guardian/data` per second, which at x120 leaves only about 5 readings in the 10-minute
forecast window.

**Backup if the network fails:** sidebar **Replay**, recording "Power cut (file power_cut.csv)",
start at hour 11.5, speed x300, Play. The same banner, countdown and alerts appear within seconds
(no Telegram in this mode).

## 3. Create the Telegram bot (no experience needed)

1. In Telegram, search for **@BotFather** (blue tick) and open the chat.
2. Send `/newbot`. Give it a name, e.g. `Cold-Room Guardian`, then a username that ends in `bot`,
   e.g. `coldroom_7ara_bot`.
3. BotFather replies with a **token** that looks like `123456789:AA...`. Treat it like a password:
   anyone who has it controls the bot.
4. Open the file `.env` in the project folder (copy `.env.example` if it does not exist) and paste
   it after `TELEGRAM_TOKEN=`, with no spaces. `.env` is in `.gitignore`, so it never goes to GitHub.
5. On the phone, open your new bot and press **Start** (or send `/start`).
6. In a browser on your own computer, open
   `https://api.telegram.org/bot<TOKEN>/getUpdates`, replacing `<TOKEN>` with your token (keep
   the word `bot` in front of it). In the text that appears, find `"chat":{"id":` followed by a
   number, e.g. `"chat":{"id":987654321,...`. That number is your **chat id**. If the page shows
   `"result":[]`, send another message to the bot and reload.
7. Put the number after `TELEGRAM_CHAT_ID=` in `.env`.
8. Run `python dashboard/telegram_bot.py` and send `/status` to the bot. It should answer.

The bot only answers the chat whose id is in `.env`. Commands from anyone else are ignored.

## 4. Notes and limits

- **Food temperature** is a virtual probe: a first-order lag of the measured air
  (`coldroom.product`, time constant from the twin, an ASSUMPTION). The countdown is the time
  until that estimated food reaches 8 °C.
- **The range shown** ("likely between") is the model-parameter uncertainty (tau ± 2 se, PCM
  conductance ± 20 %). The empirical band of `coldroom.product` needs forecast-error margins that
  this app does not compute, and the parameter range does not include model-form error.
- **Without the 4th (ambient) probe** the forecast assumes 25 °C outside
  (`SafeTimeConfig.t_out`), which is optimistic in a Tunis summer.
- **Maintenance hints** come from `coldroom.detection`, comparing compressor cycles with a normal
  profile learned on `data/generated/normal.csv`. They need several hours of data. In replays
  they also show a few "dirty condenser" hints on the refrigerant-leak run and once, late, on the
  48 h power-cut run, so they are hints, not diagnoses. Switch them off in the sidebar if needed.
- **The firmware `guardian/events` messages** (immediate power-cut notice) appear in "Recent
  events" on the dashboard. The bot sends only alerts.
