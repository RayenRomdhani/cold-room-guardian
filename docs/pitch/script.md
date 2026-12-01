# Cold-Room Guardian: pitch script

TSYP14 IEEE IAS Technical Challenge. Team 7ARA YAGHORT.
Deck: `docs/pitch/deck.pptx` (13 main slides + 4 appendix slides, built by
`python docs/pitch/build_deck.py`). The speaker notes in the deck hold the same text as this file.

There is no live demo. Slide 8 plays a pre-recorded demo video of about 90 s
(`docs/pitch/video_shotlist.md` says how to record it).

## Timing at a glance

Spoken core about 4:55, video 1:30, total 6:25. The last 35 s before 7:00 is margin.
The slides carry one visual and one or two short lines each; everything else is said, and is in the notes.

| Slide | Content | Time |
|---|---|---|
| 1 | Title: food safe until 05:29 | 0:00-0:15 |
| 2 | Summer 2026 problem | 0:15-0:45 |
| 3 | AS-IS, bottlenecks B1-B4 | 0:45-1:15 |
| 4 | State of the art and the gap | 1:15-1:40 |
| 5 | Alternatives, A/B/C matrix | 1:40-2:05 |
| 6 | Solution: sense, analyse, alert | 2:05-2:25 |
| 7 | Evidence: schematic and Wokwi (simulation status, said once) | 2:25-2:40 |
| 8 | **Demo video**: 5 s intro, ~90 s video, 5 s after | 2:40-4:20 |
| 9 | Detection and false alarms | 4:20-4:50 |
| 10 | Safe time and forecast band | 4:50-5:15 |
| 11 | Impact | 5:15-5:45 |
| 12 | What is new: four differences from the closest patent | 5:45-6:05 |
| 13 | Close: next steps (limits) and the one line; stays up during Q&A | 6:05-6:25 |
| 14-17 | Appendix A1-A4 for Q&A: detection table, forecast error, impact assumptions, BOM | Q&A only |

The spoken core is about 760 words, about 150 words a minute. If a rehearsal runs long, cut the
last sentence of slides 4 and 10 first.

## Before going on stage

- Video inserted on slide 8 (Insert > Video > This Device), set to Playback > Start: When Clicked
  On, placeholder rectangle and its label deleted. Play it once in Slide Show on the venue laptop.
- Keep the .mp4 next to the deck on the laptop and on a USB stick (PowerPoint embeds it, but a copy
  is the fallback).
- Laptop sound on, tested on the venue speakers.

## The script

Words in *italics* are cues, not spoken.

### Slide 1, Title (0:00-0:15)

Good morning. We are team 7ARA YAGHORT.
When the power goes off in a cold room, the owner has one question: how long is my food still safe?
Cold-Room Guardian answers it.

### Slide 2, The problem (0:15-0:45)

Summer 2026. STEG ran unannounced cuts across the country, with demand about thirty percent above
normal in the afternoon peak.
One economist put the direct losses above fifty million dinars, and seventy percent of restaurants
were hit. Dairies, pastry shops and fish processors keep their stock in walk-in cold rooms.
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

### Slide 4, State of the art (1:15-1:40)

Cloud loggers record the air and raise a threshold alarm. Controller makers' supervision needs
their own controllers. Patents each cover one function.
The closest, a Whirlpool patent, is a new battery-backed fridge that displays the time before its
compartment turns critical.
No product forecasts the food's safe time on a room that already exists, with a tested bound. That
is our gap.

### Slide 5, Alternatives (1:40-2:05)

Three options. A cloud logger is cheap and certifiable, but blind to the compressor and silent
during a cut: its router loses power too.
Replacing the controller does everything, but needs a technician and has no public price.
Our clamp-on retrofit scores 4.30, against 3.15 and 2.55. And inside it, ice packs beat a UPS,
which costs five to over twenty times more per kilowatt-hour stored.

### Slide 6, Solution (2:05-2:25)

So this is the box. It senses: four temperature probes, a door contact, a mains sense and a current
clamp on the compressor cable.
It analyses: fault rules on the compressor cycles, the food safe-time forecast, and the HACCP log.
And it alerts: this is what the owner sees on the phone during a cut. Plus Telegram, and a relay that staggers the restart when the power
comes back. 100 to 150 dinars of parts, and the refrigerant circuit is never touched.

### Slide 7, Evidence (2:25-2:40)

And this is not a drawing. On the left, the front-end schematic, down to the pins. On the right,
the same firmware running on a simulated ESP32 in Wokwi: it finds the four probes, connects over
MQTT, and logs a power-cut row when the mains input drops.
Our proof of concept is simulation only, from the sensors to the alerts. Here is what it does
during a power cut.

### Slide 8, Demo video (2:40-4:20)

Ninety seconds, recorded on our digital twin. Watch the time at the top.

*Click: start video.* (≈90 s)

*During the video: stay silent, the captions carry it. Face the screen, not the laptop. If the
jury looks lost, one line only:* The air climbs fast; the food lags behind. We count down on the
food.

*After the video, as the last frame holds (about 5 s):*
So the owner gets one time, food safe until 05:29, on the screen and on the phone, without opening
the door. That time is the lower end of a range, and the range is what we validated.

*If the video does not play: do not retry. Stay on the poster frame and say in 30 s:* The cut started
at 02:30; the page turned red and says keep the door closed. Ten minutes later the owner reads one
time, food safe until 05:29, and the same line went to Telegram. When the power comes back, the cut
is logged for the HACCP record. *Then go on; the 60 s saved is margin.*

### Slide 9, Detection (4:20-4:50)

Does it work? We tested it on a digital twin of a small walk-in room in a Tunis August climate.
In 160 seeded fault runs, a fouled condenser, an open door and a power cut were caught every time.
A refrigerant leak was caught in 19 of 20 runs starting at noon, but in none of 20 starting at
midnight: at night it hides in the normal summer variability.
And in 70 fresh normal days: zero false alarms, upper bound 0.30 per week.

### Slide 10, Safe time (4:50-5:15)

Without ice, the food reaches 8 degrees 138 minutes after a cut. Three kilograms of ice add 41
minutes; six add 81.
Our forecast is slightly optimistic, by 1.6 to 5.6 minutes on average, so the owner sees the lower
end of a band. That band held in 15 of 16 cuts without ice and with 3 kilograms, but only 11 of 16
with 6, below our 90 percent target.

### Slide 11, Impact (5:15-5:45)

Impact for one room. Technical: up to 81 extra minutes of safe food, and the staggered restart cuts
the peak of four rooms from 64 to 23 amps.
Economic: one avoided loss of stock worth 150 dinars pays for the box. On energy alone, the payback
is at least about 25 months, because our saving is an upper bound.
Environmental: catching a fouled condenser early saves up to 185 kilowatt-hours and 87 kilograms of
CO2 a year, again an upper bound.

### Slide 12, What is new (5:45-6:05)

What is new? Against the closest patent, four things.
One, we clamp onto a room that already exists; the patent is a new fridge.
Two, we forecast the food, not the air.
Three, we learn the room from its own compressor cycles, so nobody has to configure a thermal model.
Four, we show a tested lower bound, and we say where it holds: 15 of 16 cuts without ice, 11 of 16
with six kilograms.

### Slide 13, Close (6:05-6:25)

What is not proven yet: the twin is not calibrated on a real room, the night-time leak, and the
6 kilogram band. The path: a bench box with seeded faults and a food-simulant probe, margins
refitted on measured cuts, a pilot in one SME cold room, then EN 12830 certification.

Cold-Room Guardian: know how long the food is safe, without opening the door.
Thank you; we are happy to take your questions.

*Leave slide 13 on screen during Q&A.*

## Q&A

Jump to the appendix with the slide number typed + Enter in Slide Show: 14 detection table
(rules against Isolation Forest), 15 forecast error, 16 impact assumptions, 17 bill of materials.
Prepared answers: `docs/pitch/qa.md`.
