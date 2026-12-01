# Demo video: shot list

Status: recorded on 1 Dec 2026 and edited to 94 s, no sound: [`demo.mp4`](demo.mp4), also embedded
on slide 8 of the deck. This file is kept as the recording plan.

The pitch plays this video on slide 8 of `docs/pitch/deck.pptx`. Target length **≈90 s**
(hard limit 1:40). It shows one power cut from the owner's side:
power cut → food safe-until countdown → Telegram alert → power back.

Sources for every command and on-screen text: `dashboard/README.md` (sections 1 and 2) and
`firmware/README.md`. The times on screen (cut 02:30, safe until 05:29, power back after 1 h 0 min,
food 4.7 °C) are those of the verified twin run of 30 Nov 2026; if your run shows other values,
keep yours and change the captions to match. Never caption a number the screen does not show.

## Set-up

1. Project root, virtual environment active (`.venv\Scripts\activate`).
2. **Private MQTT prefix.** The broker is public. Generate one and put it in `.env`:
   `python -c "import secrets; print('coldroom/7ara-' + secrets.token_hex(4))"` →
   `MQTT_PREFIX=coldroom/7ara-xxxxxxxx`. If `serve.py` prints the `!!!` default-prefix warning,
   stop and fix `.env`. The prefix must not appear in the final video (crop or blur the terminal).
3. `.env` also holds `TELEGRAM_TOKEN` and the chat id of a test chat.
4. Screen at **1920×1080**, 100 % scaling, notifications off (Focus assist), browser bookmarks bar
   hidden, browser zoom 100 %, F11 full screen for the web view.
5. Terminals (start them in this order; the publisher last):

| Terminal | Command |
|---|---|
| 1 | `python dashboard/web/serve.py` |
| 2 | `python dashboard/alert_engine.py --pcm 0 --no-maintenance` |
| 3 | `python dashboard/telegram_bot.py --pcm 0` |
| 4 | `python scripts/twin_publisher.py --scenario power_cut --pcm 0 --onset-h 2.5 --cut-h 1 --hours 6 --speed 60` |

6. Open http://localhost:8600, press F11. It says "Waiting for the first reading." Send `/status`
   from the phone once: "no reading received yet" proves the bot works.

## Recording

- Windows: Xbox Game Bar, **Win+Alt+R** starts and stops recording of the active window (the
  browser). Or **OBS Studio**: Display Capture, 1920×1080, 30 fps, MP4, CQP/CRF about 20.
- Phone: built-in screen recorder for the Telegram shots (or Telegram Desktop / Web on the PC,
  recorded with the same tool).
- Wokwi: record the browser tab with the Wokwi project.
- Record each scene raw and longer than needed; cut and speed up in an editor (Clipchamp, built
  into Windows, or any editor). Export **1920×1080, 30 fps, H.264 MP4**, audio off or a quiet bed.
- Captions: one line, bottom third, Segoe UI Semibold about 44 px, white on ink #13212E at about
  80 % opacity. No logos, no emoji, no music with lyrics.

## Scenes

The publisher at `--speed 60` gives one simulated minute per second: the cut comes about 2:30 after
pressing Enter, the safe time about 10 s later, power back about 1:00 after the cut. Record
the whole run (about 4 min) in one take, then cut it down.

| # | Video time | On screen | Caption |
|---|---|---|---|
| 1 | 0:00-0:08 | Wokwi: the ESP32 circuit with 4 DS18B20 probes, serial monitor printing one CSV row every 10 s. Flip the mains switch: a `power_cut` row appears | Firmware running on a simulated ESP32 (Wokwi) |
| 2 | 0:08-0:20 | Live view, normal running: "Food is safe.", the air marker swinging in the 2-4 °C band, the food marker barely moving, the 6 h trace filling. Speed up x4 if needed | Recorded on our digital twin. Normal: air cycles at 2-4 °C, the food barely moves |
| 3 | 0:20-0:30 | The cut: the band turns red, "Power cut since 02:30. Keep the door closed.", the scale becomes a time scale, "Power off since 02:30" | 02:30: power cut. The page says: keep the door closed |
| 4 | 0:30-0:48 | The forecast window ends: **food safe until 05:29**, "Expected 05:32.", "Covered 15 of 16 test cuts.". Hold still 4 s on the big number; an editor zoom to 120 % on it is fine | Ten minutes later: food safe until 05:29, the lower end of a tested range |
| 5 | 0:48-1:02 | Phone: the Telegram alert "Power cut. Food safe until 05:29." arrives; then `/status` and the bot's reply | The same alert reaches the owner's phone |
| 6 | 1:02-1:14 | Back on the live view: the trace, room air climbing towards the 8 °C line, estimated food far below; the "now" marker walking along the bar | The air warms fast, the food lags behind: we count down on the food |
| 7 | 1:14-1:26 | Power back: "Power is back. Food is safe." with "Power back after 1 h 0 min, food reached 4.7 °C."; the alert list keeps the line; the Telegram power-back message (picture-in-picture or a 2 s cut to the phone) | Power back: the cut is logged for the HACCP record |
| 8 | 1:26-1:30 | Footer click on **HACCP log (CSV)**, the download bar, then a 2 s end card on ink: "Cold-Room Guardian" | One click: the daily HACCP record |

## Tips and fallbacks

- **Replay fallback.** If the broker is blocked or the live run misbehaves, record scenes 2-4, 6
  and 7 from the replay instead:
  `python dashboard/web/serve.py --replay data/samples/power_cut_pcm_3kg.csv --speed 300`
  (no `.env` needed). The replay has no Telegram, so record scene 5 from a live run on another
  network, or drop it and shorten the video to about 75 s. Check the replay's own times and
  change the captions (this sample uses 3 kg of ice, so its safe time differs from 05:29).
- The page falls back on its own to the recorded run after 20 s without a broker ("Broker
  blocked on this network: showing the recorded run."). Do not record that banner.
- Do not show terminals, `.env`, the Telegram token, the chat id or the MQTT prefix.
- Keep the mouse still or hidden on the live view; it is the product, not a tutorial.
- After export, insert the MP4 on slide 8: select the placeholder, Insert > Video > This Device,
  size it to the frame, Playback > Start: When Clicked On, then delete the placeholder rectangle
  and its label. Play it once in Slide Show on the venue laptop with its speakers.
