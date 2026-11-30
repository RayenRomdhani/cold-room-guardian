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
topic prefix are read from `.env` by all four programs (publisher, engine, bot, dashboard).

**Use a private topic prefix.** The demo broker is public: anyone who knows the prefix can read
the data and publish fake alerts on it. Generate a random prefix once:

```
python -c "import secrets; print('coldroom/7ara-' + secrets.token_hex(4))"
```

and put the printed value after `MQTT_PREFIX=` in `.env` (e.g. `MQTT_PREFIX=coldroom/7ara-3f9c1a2b`).
If the Wokwi ESP32 is used, set the same value in `#define MQTT_PREFIX` of your Wokwi copy of
the sketch.

```
streamlit run dashboard/app.py                                      # dashboard (opens the browser)
python dashboard/alert_engine.py --pcm 0 --no-maintenance           # alerts -> guardian/alerts
python dashboard/telegram_bot.py --pcm 0                            # alerts -> Telegram, /status
python scripts/twin_publisher.py --scenario power_cut --pcm 0 --onset-h 2.5 --cut-h 1 --hours 6 --speed 60
```

`--pcm` is the kg of ice packs in the room. Give the same value to the engine, the bot and the
dashboard sidebar.

- With no `TELEGRAM_TOKEN` in `.env` (or with `--dry-run`), the bot only prints the messages it
  would send. The token is never printed.
- `telegram_bot.py --source data` computes the alerts itself instead of reading the engine's.
  Use this only when the engine is not running. The dashboard has the same switch in its
  sidebar ("Alerts: from the alert engine" by default, or "computed here").
- `http://localhost:8501/?source=replay` opens the dashboard directly in Replay.
- In the dashboard sidebar, **Replay** plays a CSV file from `data/generated/` or `data/samples/`,
  or a fresh digital-twin run, at a speed you choose (`x60` = one simulated minute per second).
  "Ice packs (PCM), kg" must match the room: the files `pcm_3kg` and `pcm_6kg` set it themselves.
- The HACCP daily log at the bottom of the page has a **Download** button (CSV).
- Tests: `python -m pytest tests/test_dashboard.py`.

**Why `--onset-h 2.5` with no ice packs.** Without ice the forecast learns how fast the room warms
from the compressor OFF cycles *before* the cut (at least 3 of them): the twin needs about 2 h of
history, 2.5 h leaves a margin. With ice packs that history cannot be used (it would count the ice
twice), so the engine uses a commissioning value learned once on a no-ice history; then even 1 h
of history gives an estimate (`--pcm 3` and `--pcm 6` were run live with `--onset-h 1`). But the
tested range ("covered 15/16 test cuts") was measured on cuts after 12 h of normal running. On
short twin runs with ice packs, the lower end was later than the twin's true food time in some
runs (6 kg, 1 h of history: lower end 305 min vs true 294 min). In that case the dashboard and
the bot's `/status` replace the coverage with an amber line: "Range tested after ≥12 h of normal
running; only 1.0 h available. Plan for a shorter time." (the 12 h is read from
`EVALUATION.safetime_onset_h`, the cut start of the tested cuts). **For the pitch use `--pcm 0`;**
show the ice-pack cases in Replay (`pcm_3kg.csv`, `pcm_6kg.csv`, 12 h of history), or start the
publisher with `--onset-h 12` at least 12 minutes before the cut is needed. The clock shown is the
simulated clock: a twin run starts at 00:00, so the cut appears at 02:30.

## 2. Live demo script (7-minute pitch)

**Before going on stage** (10 minutes before):

1. Laptop on the projector, phone with Telegram mirrored or held up to the camera, internet on.
   `.env` holds the private `MQTT_PREFIX` (section 1) and the Telegram token and chat id.
2. Terminal 1: `streamlit run dashboard/app.py`. Open the page now: the first load of a fresh
   server took 3.9 s to the full page in Replay (1.2 s once warm), measured in a browser on the
   development laptop, and up to about 15 s in Live on a first start. Leave the browser on the
   page, sidebar **Live (MQTT)**, ice packs **0**, Alerts **from the alert engine**, and press F11.
   If the broker cannot be reached, a red line appears after 10 s: "Broker ... not reachable:
   switch to Replay (sidebar)".
3. Terminal 2: `python dashboard/alert_engine.py --pcm 0 --no-maintenance`
4. Terminal 3: `python dashboard/telegram_bot.py --pcm 0`, then send `/status` from the phone. The
   bot replies "no reading received yet", which proves it works.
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
| ~2:40 | phone | wait | Countdown: **Food safe until HH:MM** (the lower end of the tested range), "x h y min left · expected HH:MM", "Range HH:MM to HH:MM (covered 15/16 test cuts)". **Telegram** buzzes: "Power cut detected at 02:30. Estimated safe time: ... Keep the door closed." plus "To be safe, plan for HH:MM (lower end of the tested range; covered 15/16 test cuts)." |
| ~3:00 | phone | send `/status` | Bot replies: room air, estimated food temperature, outside temperature, "Food safe until ..." |
| ~3:00-3:30 | speaker | point at the chart | Room air (blue) climbs past the 8 °C line while the estimated food (purple) stays far below it, which is why the countdown is about the food |
| ~3:30 | nothing to click | power returns (simulated 03:30) | Banner **Power back**, countdown gone, compressor ON, alert feed shows "Power is back ... Maximum temperature reached ...". Telegram receives the same message |
| after | scroll down | show the **HACCP daily log** and click **Download** | One row per day: min/max/mean, door openings, power cuts with minutes, alerts sent |

The approximate times assume `--speed 60` (one simulated minute per second). If time is short,
`--speed 120` halves every delay. Use it only without the ESP32: in TWIN mode the firmware sends
at most one `guardian/data` per second, which at x120 leaves only about 5 readings in the 10-minute
forecast window.

**Backup if the network fails:** open `http://localhost:8501/?source=replay` (or sidebar
**Replay**): recording "Power cut (file power_cut.csv)", start at hour 11.5, speed x300, Play. The
cut comes after 6 s and the countdown 2 s later (no Telegram in this mode).

## 3. Create the Telegram bot (no experience needed)

1. In Telegram, search for **@BotFather** (blue tick) and open the chat.
2. Send `/newbot`. Give it a name, e.g. `Cold-Room Guardian`, then a username that ends in `bot`,
   e.g. `coldroom_7ara_bot`.
3. BotFather replies with a **token** that looks like `123456789:AA...`. Treat it like a password:
   anyone who has it controls the bot.
4. Open the file `.env` in the project folder (copy `.env.example` if it does not exist) and paste
   it after `TELEGRAM_TOKEN=`, with no spaces. `.env` is in `.gitignore`, so it never goes to GitHub.
5. On the phone, open your new bot and press **Start** (or send `/start`).
6. On the laptop, from the project folder, run

   ```
   python dashboard/telegram_bot.py --chat-id
   ```

   It prints a line like `Chat id: 987654321  (private, ...)`. If it says "No chat yet", send
   another message to the bot and run it again.
7. Put that number after `TELEGRAM_CHAT_ID=` in `.env`.
8. Check the whole chain:

   ```
   python dashboard/telegram_bot.py --test
   ```

   The phone receives "Cold-Room Guardian: test message, the bot is working." and the terminal
   prints "Test message sent".
9. Run `python dashboard/telegram_bot.py` and send `/status` to the bot. It should answer.

Both helpers read the token from `.env` only and never print it, so there is no need to paste the
token into a browser address (which would leave it in the browser history). The `--chat-id` and
`--test` options are setup helpers adapted from the Group 4 prototype.

The bot only answers the chat whose id is in `.env`. Commands from anyone else are ignored.

## 4. Notes and limits

- **Food temperature** is a virtual probe: a first-order lag of the measured air
  (`coldroom.product`, time constant from the twin, an ASSUMPTION). The countdown is the time
  until that estimated food reaches 8 °C.
- **"Food safe until"** is the lower end of the range measured on separate test cuts by
  `scripts/run_all.py` (forecast − margin), read from `results/safetime_margins.json` or
  `results/table_safetime.csv`. "Expected" is the forecast itself, which was optimistic in every
  test cut, by a few minutes. The coverage next to the range is read from the same file. At the
  time of writing: 15/16 test cuts with 0 kg and with 3 kg, 11/16 with 6 kg. Margins exist only
  for 0, 3 and 6 kg; for any other value the screen says "range not validated for X kg" and
  shows the forecast alone. Without the results file there is no range either.
- **Without the 4th (ambient) probe** the forecast assumes 25 °C outside
  (`SafeTimeConfig.t_out`). The countdown then shows a red warning: in the tests it was
  optimistic, with a mean error of 30 to 51 min (`results/table_safetime.csv`).
- **Maintenance hints** come from `coldroom.detection`, comparing compressor cycles with a normal
  profile learned on `data/generated/normal.csv`. They need several hours of data and are
  shown once per fault per recording. Measured in `results/table_detection.csv` (headline, 40
  twin runs per fault): a dirty condenser was found in 100 % of runs with no other rule firing;
  a refrigerant leak was found in 47.5 % of runs, and in 70 % of the leak runs another rule also
  fired after the leak started. So they are hints, not diagnoses. Keep them off
  for the pitch (`--no-maintenance`, sidebar "Maintenance checks").
- **The firmware `guardian/events` messages** (immediate power-cut notice) appear in "Recent
  events" on the dashboard. The bot sends only alerts.
