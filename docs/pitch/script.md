# Cold-Room Guardian: pitch script

TSYP14 IEEE IAS Technical Challenge. Team 7ARA YAGHORT.
Deck: `docs/pitch/deck.pptx` (14 main slides + 4 appendix slides). This file is the text of the deck's speaker notes; if they change, change both.

There is no live demo. Slide 8 plays the recorded demo video embedded in the deck (also in the repository: `docs/pitch/demo.mp4`, 94 s, no sound).

## Timing at a glance

Total 6:30 including the video; the rest of the 7:00 is margin.

| Slide | Title | Time |
|---|---|---|
| 1 | Cold-Room Guardian | 0:00-0:15 |
| 2 | Summer 2026 cuts put food cold rooms at risk | 0:15-0:45 |
| 3 | Watched by hand, with four hidden bottlenecks | 0:45-1:15 |
| 4 | No one forecasts the food's safe time today | 1:15-1:40 |
| 5 | The retrofit wins: 4.30 against 3.15 and 2.55 | 1:40-2:05 |
| 6 | One box beside the room: sense, analyse, alert | 2:05-2:25 |
| 7 | The same firmware runs on a simulated ESP32 in Wokwi | 2:25-2:40 |
| 8 | A power cut, from the owner's side | 2:40-4:20 |
| 9 | 3 faults caught every time; 0 false alarms in 70 days | 4:20-4:50 |
| 10 | Ice adds up to 81 min; the forecast errs by minutes | 4:50-5:15 |
| 11 | Impact per room: food, grid peak and energy | 5:15-5:45 |
| 12 | What is new: four differences from the closest patent | 5:45-6:05 |
| 13 | Not proven yet, and the path to a pilot | 6:05-6:20 |
| 14 | Know how long the food is safe, without opening the door. | 6:20-6:30 |
| 15-18 | Appendix A1-A4 for Q&A | Q&A only |

## Before going on stage

- Play slide 8 once in Slide Show on the venue laptop (the video is embedded and starts on click).
- Keep `demo.mp4` on the laptop and on a USB stick as a fallback.

## The script

### Slide 1: Cold-Room Guardian (0:00-0:15)

Good morning. We are team 7ARA YAGHORT.
When the power goes off in a cold room, the owner has one question: how long is my food still safe?
Cold-Room Guardian answers it.

### Slide 2: Summer 2026 cuts put food cold rooms at risk (0:15-0:45)

Summer 2026. STEG ran unannounced cuts across the country, with demand about thirty percent above normal in the afternoon peak.
One economist put the direct losses above fifty million dinars, and seventy percent of restaurants were hit.
Dairies, pastry shops and fish processors keep their stock in walk-in cold rooms.
And the law already asks meat establishments for automatic temperature recorders, with records kept for a year. In practice, we see a thermometer and a paper log.

### Slide 3: Watched by hand, with four hidden bottlenecks (0:45-1:15)

Here is the process today.
Someone reads a thermometer two or three times a day. Nobody watches the compressor, so a dirty condenser or a leak stays hidden until the breakdown.
During a cut nobody knows the safe time, so staff open the door to check, which warms the room, or they throw the stock away.
And when the power returns, every compressor starts at once, just when the grid is weakest.
Four bottlenecks, B1 to B4.

### Slide 4: No one forecasts the food's safe time today (1:15-1:40)

Cloud loggers record the air and raise a threshold alarm. Controller makers' supervision needs their own controllers. Patents each cover one function.
The closest, a Whirlpool patent, is a new battery-backed fridge that displays the time before its compartment turns critical.
No product forecasts the food's safe time on a room that already exists, with a tested bound. That is our gap.
(If asked: patent US 9,651,286 from Copeland, current-based charge estimation, is still active to 2030; it needs a liquid-line probe on the circuit.)

### Slide 5: The retrofit wins: 4.30 against 3.15 and 2.55 (1:40-2:05)

Three options. A cloud logger is cheap and certifiable, but blind to the compressor and silent during a cut: its router loses power too.
Replacing the controller does everything, but needs a technician and has no public price.
Our clamp-on retrofit scores 4.30, against 3.15 and 2.55. And inside it, ice packs beat a UPS, which costs five to over twenty times more per kilowatt-hour stored.
(If asked: moving any single weight by 0.05 shifts the gap by at most 0.25; only making EN 12830 certification a pass-or-fail gate flips the ranking.)

### Slide 6: One box beside the room: sense, analyse, alert (2:05-2:25)

So this is the box. It senses: four temperature probes, a door contact, a mains sense and a current clamp on the compressor cable.
It analyses: fault rules on the compressor cycles, the food safe-time forecast, and the HACCP log.
And it alerts: a live web view, Telegram, and a relay that staggers the restart when the power comes back.
100 to 150 dinars of parts, and the refrigerant circuit is never touched.

### Slide 7: The same firmware runs on a simulated ESP32 in Wokwi (2:25-2:40)

And this is not a drawing. The same firmware, with the same pins, compiles and runs on a simulated ESP32 in Wokwi: four probes, door and mains inputs, the current input, publishing over MQTT.
Our proof of concept is simulation only, from the sensors to the alerts. Here is what it does during a power cut.

### Slide 8: A power cut, from the owner's side (2:40-4:20)

Before: "Ninety seconds, recorded on our digital twin. Watch the time at the top." Click: start video.
During the video, stay silent; the captions carry it. At most one line: "The air climbs fast; the food lags behind. We count down on the food."
After the video (10 s): "So the owner gets one time, food safe until 05:29, on the screen and on the phone, without opening the door. That time is the lower end of a range, and the range is what we validated."
If the video fails: stay on this slide, narrate the poster frame in 30 s, move on.

### Slide 9: 3 faults caught every time; 0 false alarms in 70 days (4:20-4:50)

Does it work? We tested it on a digital twin of a small walk-in room in a Tunis August climate.
In 160 seeded fault runs, a fouled condenser, an open door and a power cut were caught every time.
A refrigerant leak was caught in 19 of 20 runs starting at noon, but in none of 20 starting at midnight: at night it hides in the normal summer variability.
And in 70 fresh normal days: zero false alarms, upper bound 0.30 per week.

### Slide 10: Ice adds up to 81 min; the forecast errs by minutes (4:50-5:15)

Without ice, the food reaches 8 degrees 138 minutes after a cut. Three kilograms of ice add 41 minutes; six add 81.
Our forecast is slightly optimistic, by 1.6 to 5.6 minutes on average, so the owner sees the lower end of a band.
That band held in 15 of 16 cuts without ice and with 3 kilograms, but only 11 of 16 with 6, below our 90 percent target.
The model form fits 15 published warming curves, within 0.11 to 1.09 degrees without ice.

### Slide 11: Impact per room: food, grid peak and energy (5:15-5:45)

Impact for one room. Technical: up to 81 extra minutes of safe food, and the staggered restart cuts the peak of four rooms from 64 to 23 amps.
Economic: one avoided loss of stock worth 150 dinars pays for the box. On energy alone, the payback is at least about 25 months, because our saving is an upper bound.
Environmental: catching a fouled condenser early saves up to 185 kilowatt-hours and 87 kilograms of CO2 a year, again an upper bound.

### Slide 12: What is new: four differences from the closest patent (5:45-6:05)

What is new? Against the closest patent, four things.
One, we clamp onto a room that already exists; the patent is a new fridge.
Two, we forecast the food, not the air.
Three, we learn the room from its own compressor cycles, so nobody has to configure a thermal model.
Four, we show a tested lower bound, and we say where it holds: 15 of 16 cuts without ice, 11 of 16 with six kilograms.

### Slide 13: Not proven yet, and the path to a pilot (6:05-6:20)

Not proven yet: the twin is not calibrated on a real room, the night-time leak, and the 6 kilogram band.
The path: a bench box with seeded faults and a food-simulant probe, margins refitted on measured cuts, a pilot in one SME cold room, then EN 12830 certification.

### Slide 14: Know how long the food is safe, without opening the door. (6:20-6:30)

Cold-Room Guardian: know how long the food is safe, without opening the door. Thank you; we are happy to take your questions.

## Q&A

Jump to the appendix by typing the slide number + Enter in Slide Show: 15 Simple rules out-detect an Isolation Forest, 16 The forecast errs by minutes, on the optimistic side, 17 Impact assumptions: payback at least about 25 months, 18 Bill of materials: off-the-shelf parts, circuit untouched.
Prepared answers: `docs/pitch/qa.md`.
