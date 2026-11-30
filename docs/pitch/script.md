# Cold-Room Guardian: pitch script

TSYP14 IEEE IAS Technical Challenge, Day 2. Team 7ARA YAGHORT.
Deck: `docs/pitch/deck.pptx` (13 slides, built by `python docs/pitch/build_deck.py`).
Live demo steps: `dashboard/README.md`, section 2. This script follows them exactly.

Two people on stage:

- **Speaker**: talks, advances the slides, holds up the phone when Telegram buzzes.
- **Operator**: at the laptop. Starts the publisher, switches the projector between the deck and
  the browser, sends `/status` from the phone (or hands it to the speaker), clicks the HACCP link.

## Timing at a glance

The brief gives 5 min of pitch; the organisers gave 7 min including the demo. The spoken core is
5:00. The live demo adds about 1:30 and can stretch to 2:00, so the full version ends at 6:30 to
7:00.

| Slide | Content | Core (no live demo) | Full (with live demo) |
|---|---|---|---|
| 1 | Title | 0:00-0:15 | 0:00-0:15 |
| 2 | Summer 2026 problem | 0:15-0:45 | 0:15-0:45 (operator starts the publisher at 0:20) |
| 3 | AS-IS, B1-B4 | 0:45-1:15 | 0:45-1:15 |
| 4 | State of the art and the gap | 1:15-1:45 | 1:15-1:45 |
| 5 | Alternatives, A/B/C matrix | 1:45-2:10 | 1:45-2:10 |
| 6 | Solution: sense, analyse, alert | 2:10-2:35 | 2:10-2:35 |
| 7 | Live demo title | 2:35-2:40 | 2:35-2:40 |
| live | Browser, live power cut | (skipped) | 2:40-4:10 |
| 8 | Recorded run (fallback, or recap) | 2:40-3:00 | 4:10-4:30 |
| 9 | Detection and false alarms | 3:00-3:30 | 4:30-5:00 |
| 10 | Safe time and forecast band | 3:30-4:00 | 5:00-5:30 |
| 11 | Impact | 4:00-4:30 | 5:30-6:00 |
| 12 | Limits and path | 4:30-4:50 | 6:00-6:20 |
| 13 | Close | 4:50-5:00 | 6:20-6:30 |

The 30 s left before 7:00 is the margin for the demo. The spoken core is about 770 words, so the
pace is about 155 words a minute: calm, but no pauses to spare. If a rehearsal runs long, cut the last
sentence of slides 4 and 10 first.

## Before going on stage (10 minutes before)

All terminals in the project root, virtual environment active, `.env` holding the private
`MQTT_PREFIX`, the Telegram token and the chat id (`dashboard/README.md`, sections 1 and 3).

| Terminal | Command | Check |
|---|---|---|
| 1 | `python dashboard/web/serve.py` | `web view on http://localhost:8600 (live, prefix ...)` |
| 2 | `python dashboard/alert_engine.py --pcm 0 --no-maintenance` | `MQTT connected ... subscribed to ...` |
| 3 | `python dashboard/telegram_bot.py --pcm 0` | send `/status` from the phone: "no reading received yet" |
| 4 | type, do NOT run yet: `python scripts/twin_publisher.py --scenario power_cut --pcm 0 --onset-h 2.5 --cut-h 1 --hours 6 --speed 60` | cursor waiting |

- Open http://localhost:8600 in the browser, press F11. It says "Waiting for the first reading."
  Leave it on a second desktop or behind the slideshow, ready to switch with Alt+Tab.
- Start the engine, the bot and the page **before** the publisher: a listener that joins late misses
  the history the forecast learns from.
- Open `deck.pptx`, start the slideshow on slide 1. Phone with Telegram open, sound on.
- Keep `dashboard/web/serve.py --replay data/generated/power_cut.csv --speed 60` ready as a second
  fallback (no Telegram in replay).

Why the publisher starts at 0:20: at `--speed 60` the twin cuts the mains 2 min 30 s after start
(simulated 02:30), so the cut lands at about 2:50 on the pitch clock, ten seconds after the
projector switches to the browser.

## The script

Times are the full version. Words in *italics* are cues, not spoken.

### Slide 1, Title (0:00-0:15)

Good morning. We are team 7ARA YAGHORT.
When the power goes off in a cold room, the owner has one question: how long is my food still safe?
Cold-Room Guardian answers it.

### Slide 2, The problem (0:15-0:45)

*Operator: as the speaker says "Summer 2026", press Enter in terminal 4 to start the publisher
(target 0:20). Say nothing; the jury does not need to see it.*

Summer 2026. STEG ran unannounced cuts across the country, with demand about thirty percent above
normal in the afternoon peak.
One economist put the direct losses above fifty million dinars, and seventy percent of restaurants
were hit.
Dairies, pastry shops and fish processors keep their stock in walk-in cold rooms.
And the law already asks meat establishments for automatic temperature recorders, with records kept
for a year. In practice, we see a thermometer and a paper log.

### Slide 3, AS-IS (0:45-1:15)

Here is the process today.
Someone reads a thermometer two or three times a day. Nobody watches the compressor, so a dirty
condenser or a leak stays hidden until the breakdown.
During a cut nobody knows the safe time, so staff open the door to check, which warms the room, or
they throw the stock away.
And when the power returns, every compressor starts at once, just when the grid is weakest.
Four bottlenecks, B1 to B4.

### Slide 4, State of the art (1:15-1:45)

Cloud loggers record the air and raise a threshold alarm. Controller makers' supervision needs their
own controllers. Patents each cover one function.
The closest, a Whirlpool patent, is a new battery-backed fridge that displays the time before its
compartment turns critical.
We differ in four ways: we clamp onto an existing room, we forecast the food rather than the air,
we learn the room from its own compressor cycles, and we show a tested lower bound.

### Slide 5, Alternatives (1:45-2:10)

Three options. A cloud logger is cheap and certifiable, but blind to the compressor and silent during
a cut: its router loses power too.
Replacing the controller does everything, but needs a technician and has no public price.
Our clamp-on retrofit scores 4.30, against 3.15 and 2.55. And inside it, ice packs beat a UPS, which
costs five to over twenty times more per kilowatt-hour stored.

### Slide 6, The solution (2:10-2:35)

So this is the box. It senses: four temperature probes, a door contact, a mains sense and a current
clamp on the compressor cable.
It analyses: fault rules on the compressor cycles, the food safe-time forecast, and the HACCP log.
And it alerts: a live web view, Telegram, and a relay that staggers the restart when the power comes
back.
100 to 150 dinars of parts, and the refrigerant circuit is never touched.

### Slide 7, Live demo (2:35-2:40)

Let me show you a power cut, live.

*Operator: switch the projector to the browser (Alt+Tab, page already in F11).*

### Live demo (2:40-4:10)

| Pitch clock | What happens on screen | Speaker says | Operator |
|---|---|---|---|
| 2:40 | "Food is safe." Air marker swinging inside the 2-4 °C band, food marker almost still, trace filling | This is what the owner sees: one sentence, food is safe. The thin line is the air, cycling with the compressor inside its band. The heavy line is our estimate of the food, which barely moves. | nothing |
| ~2:50 | Mains cut (simulated 02:30). The band turns red: "Power cut since 02:30. Keep the door closed." The scale becomes a time scale | The power just went off. The whole page turns red with one instruction: keep the door closed. The scale has become a clock. | nothing |
| ~3:00 | Forecast window ends. "Food safe until 05:29", "Expected 05:32.", "Covered 15 of 16 test cuts." Alert line "Power cut. Food safe until 05:29." Telegram buzzes | Ten minutes of data later, one time: food safe until 05:29. That is the lower end of our tested range. And the owner's phone has just buzzed with the same line. | hand the phone to the speaker, or hold it up |
| ~3:10 | Phone | The owner can also ask at any time. | send `/status`; the bot replies with air, food estimate, outside temperature and "Food safe until ..." |
| ~3:15-3:45 | Trace: air climbing toward 8 °C, food far below, "now" marker walking along the bar | Look at the trace. The air climbs fast toward 8 degrees, but the food lags far behind. That is why we count down on the food, not the air. An air alarm would have sent this owner to throw away good stock. | nothing |
| ~3:50 | Power back (simulated 03:30): "Power is back. Food is safe." and "Power back after 1 h 0 min, food reached 4.7 °C." Telegram gets the power-back message | Power is back after one hour. The food reached 4.7 degrees, far from the limit, and the cut stays in the log. | nothing |
| ~4:00 | Footer link | And the HACCP record is one click: one row per day, with every cut in minutes and every alert sent. | click **HACCP log (CSV)** in the footer; the browser downloads `haccp_daily_log.csv` |
| 4:10 | | | switch back to the slideshow, slide 8 |

The clock values are those of the verified run of 30 Nov 2026 (twin seed 1); the same command gives
the same times.

**If the timing drifts.** Early at slide 7: switch anyway and describe the normal state for longer.
Late: the page may already be red; start at "The power went off at 02:30". Later than about 3:50 on
the pitch clock: the cut is over; skip the browser and use slide 8.

**If the demo fails.** If the page says "Broker not reachable." or nothing moves within 10 s: do not
debug. Either click "open the replay view" in that message (cut at simulated 12:00, forecast 10 s
later, food safe until 14:16, no Telegram; end the story at the forecast), or go straight back to
the deck and give slide 8 the full fallback narration below.

### Slide 8, Recorded run (4:10-4:30)

After a live demo (recap, 20 s):
This is the frame you just saw. Ten minutes into the cut, the owner reads one time: food safe until
05:29. That is the lower end of our range; the forecast itself said 05:32, and that range covered 15
of 16 test cuts.

If there was no live demo (fallback, about 1:30; in the 5:00 core, use only the first three
sentences):
This is a recorded run on our digital twin. The cut started at 02:30; the page turned red and says
keep the door closed. Ten minutes later, the owner reads one time: food safe until 05:29, the lower
end of a range that covered 15 of 16 test cuts. The same line went to the owner's phone on Telegram.
Look at the trace: the air climbs fast toward 8 degrees, the food lags far behind. That is why we
count down on the food, not the air. When the power came back after an hour, the food had reached
4.7 degrees, and the cut went into the HACCP log.

### Slide 9, Detection (4:30-5:00)

Does it work? Our proof of concept is simulation: a digital twin of a small walk-in room in a Tunis
August climate, with the firmware running in Wokwi.
In 160 seeded fault runs, a fouled condenser, an open door and a power cut were caught every time.
A refrigerant leak was caught in 19 of 20 runs starting at noon, but in none of 20 starting at
midnight: at night it hides in the normal summer variability.
And in 70 fresh normal days: zero false alarms, upper bound 0.30 per week.

### Slide 10, Safe time (5:00-5:30)

Without ice, the food reaches 8 degrees 138 minutes after a cut. Three kilograms of ice add 41
minutes; six add 81.
Our forecast is slightly optimistic, by 1.6 to 5.6 minutes on average, so the owner sees the lower
end of a band.
That band held in 15 of 16 cuts without ice and with 3 kilograms, but only 11 of 16 with 6, below
our 90 percent target.
The model form fits 15 published warming curves, within 0.11 to 1.09 degrees without ice.

### Slide 11, Impact (5:30-6:00)

Impact for one room. Technical: up to 81 extra minutes of safe food, and the staggered restart cuts
the peak of four rooms from 64 to 23 amps.
Economic: one avoided loss of stock worth 150 dinars pays for the box. On energy alone, the payback
is at least about 25 months, because our saving is an upper bound.
Environmental: catching a fouled condenser early saves up to 185 kilowatt-hours and 87 kilograms of
CO2 a year, again an upper bound.

### Slide 12, Limits and path (6:00-6:20)

Not proven yet: the twin is not calibrated on a real room, the night-time leak, and the 6 kilogram
band.
The path: a bench box with seeded faults and a food-simulant probe, margins refitted on measured
cuts, a pilot in one SME cold room, then EN 12830 certification.

### Slide 13, Close (6:20-6:30)

Cold-Room Guardian: know how long the food is safe, without opening the door. Thank you; we are
happy to take your questions.

*Leave slide 13 up during the Q&A. Answers: `docs/pitch/qa.md`.*

## Rehearsal checklist

- Run the full version twice with a stopwatch; the demo row times must land within 10 s.
- Run once with the network off to rehearse the fallback (slide 8, full narration).
- Say every number exactly as written; the leak is always "19 of 20 at noon, none of 20 at
  midnight", never a pooled rate.
- After the pitch: stop terminal 4 (Ctrl+C) so the public broker does not keep receiving data.
