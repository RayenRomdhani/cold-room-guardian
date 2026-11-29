# Analog front-end check (Falstad CircuitJS)

Wokwi stays the firmware simulator. It runs the ESP32 sketch, the DS18B20 probes, the switches
and MQTT (see `../README.md`). Wokwi cannot show the analog voltages of the real sensor front-end,
and CircuitJS cannot run ESP32 code. So the two tools do different jobs. This folder holds a
CircuitJS circuit that checks the voltages reaching the ESP32 pins on the real hardware.

**Status: not run.** The circuit file was written by hand from the CircuitJS source code (field
order of each element's `dump()` method). It has not been opened in CircuitJS yet. The values below
are worked out by hand. See "Manual check" at the end.

## Files

| File | Content |
|---|---|
| `analog_frontend.circuitjs.txt` | the circuit in CircuitJS text export format (File > Import From Text) |
| `../../scripts/circuitjs_link.py` | makes the share link below from the text file |

To make the link again after editing the circuit:

```
python scripts/circuitjs_link.py firmware/circuit/analog_frontend.circuitjs.txt
```

`tests/test_circuitjs_link.py` checks that this README holds the link of the current file.

## Link

Open this link to load the circuit in the CircuitJS web app:

https://www.falstad.com/circuit/circuitjs.html?ctz=CQAgjCAMB0l5EwwEx2QdnQZkgDmQGwCcR6IArJBRVeQKYC0YYAUAB4hbKfcAsBBTuRC9wggMIB7ADYATBgCVJkgLYAdAM4BxAK4BDAE6yAlnoB2AGk0BRAMoAFLpvN7pkgOaaAZgclmALgx0ZrKaABT+dHrqGugAggpxmgCacVoAEgDyCgAqAJTsPBSC5FglRCLg3ADqkgDWAO7GmgY6Zhqa-gAWdN7GBioNhnQA3J1dxh0aXsbSvRp+0gCemgDGPat1U93zLm6eGhrG7maumnMAbnTSGtCFXCBEglhgFSSVYNxhemB5mrbiHIMBBYYGQcjOfyaCEaJIaAYaABcmjA0F4YF4mgAapoAA5ROosBRiKhgAik8lVXBQGm8KhYaBYGlUGDkFgGEmcslUZDkQSk+CQdmc3mCblCbgC+AsdycrDkbjirC4UQslgNEV8x6CUVQFirbUgXVPCU0sCMcHgaAEYSom3qw3yxWUp16zKG3W8am6iBCi6anW4b1a0k0K3o3jIX3M6Bs1BkZBBo1axPe5CiURaewASUyWExGjCMLiBQ5qeTgeprqlgqFsvLrobKuZDvLusbIZYuNN7YVpogkplptdI+bao1HcE6J1ne704rIjJ-c4etl89d67Heo4D3XvDI6Iqok+IDobHxq38yI0ACNTFM7TCsVYNFiVHo2JoGZACNiX2-jDMTQUALLFCl4L1DXQXg3iPKoQG+ZA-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

The link holds the whole circuit (compressed, no server copy). If the link is too long for a chat
tool, open https://www.falstad.com/circuit/circuitjs.html and paste the text file with
File > Import From Text.

## What the circuit shows

Four sub-circuits, drawn left to right, top row then bottom row. GPIO names are CircuitJS labelled
nodes. Each pin voltage has a voltmeter readout (CircuitJS "output" element), and text notes give
the expected values. The pins match the `#define`s in `../cold_room_guardian/cold_room_guardian.ino`:
`PIN_CURRENT 34`, `PIN_MAINS 16`, `PIN_DOOR 15`, `PIN_ONEWIRE 4`.

### (a) SCT-013-005 current clamp on GPIO34

The clamp has a built-in burden and gives a voltage: 5 A rms in gives 1 V rms out (SCT-013-005
datasheet, as quoted in the sketch, `SCT013_A_PER_V 5.0`). The output is ratiometric, so
V_rms = I_rms / 5 A × 1 V. CircuitJS models it as an ideal 50 Hz AC source.
ASSUMPTION: the clamp's own output resistance (the built-in burden) is left out. Only the
high-impedance ADC input loads it, so it would change the reading by much less than 1 mV.

The source sits in series between the bias point and GPIO34, as in `../README.md` (one clamp
lead to the bias point, the other to GPIO34). The bias is 2 × 10 kΩ from 3.3 V to GND with
10 µF from the bias point to GND (values from `../README.md`).

The circuit holds three copies of the same front-end side by side, one per load case. In reality
there is one clamp. The cases are:

| Case | Current (rms) | Source of the current |
|---|---|---|
| a1 | 5 A | clamp full scale (SCT-013-005 rating) |
| a2 | 2.4 A | v2 twin, `normal` scenario over 24 h: 95th percentile of `current_A` while running, 2.40 A (computed with `coldroom.twin_v2.simulate("normal", hours=24)`); the restart study reports 2.39 A at a 15:00 summer ambient (task 9 report) |
| a3 | 2.2 A | same twin run: mean running current 2.16 A, rounded to 2.2 A |

The 10 MΩ resistor on each GPIO34 node stands for the ADC input. It is a modelling choice so that
the node has a DC path, not an ESP32 datasheet value. Any value far above 10 kΩ gives the same
reading. The 10 µF capacitor starts charged to 1.65 V, so the bias is settled from t = 0.

**Hand calculation**

- Bias, unloaded: V_bias = 3.3 V × 10 kΩ / (10 kΩ + 10 kΩ) = **1.65 V**.
- Bias with the 10 MΩ load: 10 kΩ ∥ 10 MΩ = 9.990 kΩ, so
  V_bias = 3.3 × 9.990 / (10 + 9.990) = 1.6492 V. CircuitJS should show about **1.649 V**.
  On the real board the ADC load is far smaller, so 1.65 V holds.
- Bias source resistance: 10 kΩ ∥ 10 kΩ = 5 kΩ. Time constant 5 kΩ × 10 µF = 50 ms. At 50 Hz
  the capacitor's impedance is 1 / (2π × 50 Hz × 10 µF) = 318 Ω, so the AC ripple on the bias is
  negligible (the AC current through 10 MΩ is about 0.14 µA peak, 0.14 µA × 318 Ω ≈ 45 µV).
- Peak clamp voltage: V_pk = I_rms / 5 A × 1 V × √2.
- GPIO34 swings between V_bias − V_pk and V_bias + V_pk.

| Case | V_rms | V_pk | GPIO34 max | GPIO34 min | CircuitJS expected (Vmax / Vmin probes) |
|---|---|---|---|---|---|
| a1, 5 A | 1.000 V | 1.414 V | 1.65 + 1.414 = **3.06 V** | 1.65 − 1.414 = **0.24 V** | about 3.06 V / 0.24 V |
| a2, 2.4 A | 0.480 V | 0.679 V | **2.33 V** | **0.97 V** | about 2.33 V / 0.97 V |
| a3, 2.2 A | 0.440 V | 0.622 V | **2.27 V** | **1.03 V** | about 2.27 V / 1.03 V |

(With the 1.649 V simulated bias, every CircuitJS reading is about 1 mV lower than the table.)

**What this means for the ADC.** The sketch keeps the default 11 dB attenuation
(`analogReadResolution(12)` only). Espressif's ESP-IDF v4.4 ADC guide gives a measurable range of
150-2450 mV for ESP32 at 11 dB (ADC_ATTEN_DB_11). So:

- The normal running current (2.2-2.4 A) stays inside the range: 0.97-2.33 V.
- The 5 A peak (3.06 V) is **above** 2.45 V. The readings clip there. The top of the linear
  range is reached at I_rms = (2.45 − 1.65) V / √2 × 5 A/V = **2.83 A rms**.
- The 2.4 A case peaks at 2.33 V, only 0.12 V below the limit.
- So "0-5 A" in the sketch is the clamp rating, not the measurable range. Above about 2.8 A rms
  the computed RMS will read low. The running current sits under that limit. A start-up inrush
  (several times the running current, see `RestartParams.inrush_factor`) clips, which is fine for
  "compressor on/off" but not for measuring the inrush.

### (b) Mains-present detect on GPIO16

A certified 5 V USB charger plugged into the room's circuit feeds a divider to GPIO16. No 230 V
reaches the board. The switch in CircuitJS stands for the charger output: closed = mains present,
open = power cut. GPIO16 is `pinMode(PIN_MAINS, INPUT)`, no internal pull, so the divider's lower
resistor pulls the pin to 0 V during a cut.

Values (E12 series): R_top = **12 kΩ**, R_bottom = **18 kΩ**.

- V_GPIO16 = 5 V × 18 kΩ / (12 kΩ + 18 kΩ) = **3.00 V** (mains present), **0 V** (cut).
- Divider current: 5 V / 30 kΩ = 0.167 mA.
- With the USB supply tolerance of 4.75-5.25 V (USB 2.0 specification, VBUS at the connector;
  not opened in this session): 2.85-3.15 V. That stays at or below 3.3 V.
- It stays above the ESP32 input-high threshold of 0.75 × VDD = 2.475 V (ESP32 datasheet, DC
  characteristics; not opened in this session).

CircuitJS expected: the GPIO16 readout shows **3 V** with the switch closed and **0 V** open.

Why not 10 kΩ / 20 kΩ (the example in `../README.md`): 20 kΩ is not an E12 value, and
5 V × 20 / 30 = 3.33 V is slightly above 3.3 V, or 3.50 V at 5.25 V.

### (c) Door reed switch on GPIO15

A reed switch from GPIO15 to GND. The sketch uses `pinMode(PIN_DOOR, INPUT_PULLUP)`, so the pull-up
is the ESP32's internal one and no external resistor is fitted. Door closed = magnet at the reed =
contact closed = LOW. Door open = contact open = HIGH (`door_open` = 1).

ASSUMPTION: the internal pull-up is modelled as 45 kΩ, the typical value usually quoted from the
ESP32 datasheet (not opened in this session). The logic levels do not depend on the exact value.

- Door closed: V_GPIO15 = **0 V**, current 3.3 V / 45 kΩ = 73 µA.
- Door open: V_GPIO15 = **3.3 V** (no load on the pin).

CircuitJS expected: 0 V with the switch closed (as loaded), 3.3 V after clicking it open.

### (d) 1-Wire bus pull-up on GPIO4

The four DS18B20 probes (room, evaporator, condenser, ambient) share one bus on GPIO4 with a
4.7 kΩ pull-up to 3.3 V (team's sketch and `../diagram.json`; 4.7 kΩ is also the pull-up in the
DS18B20 datasheet's typical circuit, not opened in this session). The switch stands for the
master or a probe pulling the data line low.

- Bus idle (switch open, as loaded): V_GPIO4 = **3.3 V**.
- Pulled low: **0 V**, current 3.3 V / 4.7 kΩ = **0.70 mA** through the pull-up.

The DS18B20 itself is a digital device (timed 1-Wire slots, ROM codes, conversions). CircuitJS does
not model that protocol. Wokwi simulates the four probes with the real firmware.

## Component values

| Part | Value | Source |
|---|---|---|
| Clamp transfer ratio | 5 A rms → 1 V rms | SCT-013-005 datasheet, as quoted in the sketch (`SCT013_A_PER_V`) |
| Clamp output resistance | not modelled | ASSUMPTION (ideal source; see (a)) |
| Bias divider | 2 × 10 kΩ | `../README.md` real-hardware notes |
| Bias capacitor | 10 µF | `../README.md` real-hardware notes |
| ADC input model | 10 MΩ | modelling choice, not a datasheet value |
| ADC range at 11 dB | 150-2450 mV | Espressif ESP-IDF v4.4 programming guide, ESP32 ADC |
| Running current | 2.2 A (mean 2.16 A), 2.4 A (95th percentile 2.40 A) | v2 twin `normal` 24 h run (computed); task 9 report 2.39 A |
| Mains divider | 12 kΩ / 18 kΩ (E12) | design choice, computed above |
| USB VBUS range | 4.75-5.25 V | USB 2.0 specification (not opened in this session) |
| ESP32 V_IH | 0.75 × VDD | ESP32 datasheet (not opened in this session) |
| Door pull-up | internal, about 45 kΩ | sketch `INPUT_PULLUP`; value ASSUMPTION |
| 1-Wire pull-up | 4.7 kΩ | team's sketch, `../diagram.json` |
| Simulation time step | 10 µs | choice: 2000 steps per 50 Hz cycle |

## How the file was written

The text format is CircuitJS's own export format. The first line is the options line
(`$ flags timestep speed current-bar voltage-range power-bar min-timestep`). Each later line is one
element, with the fields in the order of that element's `dump()` method in the circuitjs1 source
(`src/com/lushprojects/circuitjs1/client/*Elm.java`):

| Code | Element | Fields after `x1 y1 x2 y2 flags` |
|---|---|---|
| `R` | DC rail (one post) | waveform, frequency, max voltage, bias, phase, duty |
| `v` | voltage source, (x1,y1) is the − terminal | waveform (1 = AC), frequency, amplitude (peak), bias, phase, duty |
| `r` | resistor | resistance |
| `c` | capacitor | capacitance, voltage difference, initial voltage |
| `s` | switch | position (0 = closed, 1 = open), momentary |
| `w` | wire | (none) |
| `g` | ground | symbol type |
| `207` | labelled node | name (escaped: `\s` for a space) |
| `O` | output / voltmeter readout (flag 1 = show the value) | scale |
| `p` | probe between two posts | meter (2 = Vmax, 3 = Vmin), scale |
| `x` | text | size, text (escaped) |
| `o` | scope (after all elements) | element index, speed, value, flags, V scale, A scale, position, plot count |

The three scopes show the Vmax probe of each SCT-013 case, with the max and min values on
(scope flags 4354 = plots format + voltage + max + min).

## Manual check (TODO for the team)

Not done yet. No CircuitJS reading is claimed in this README.

1. Open the link above in a desktop browser. The circuit should load with three SCT-013 copies
   on the top row and the mains, door and 1-Wire circuits on the bottom row. If a part is missing
   or a wire hangs loose, the text format has a mistake: report the line.
2. Let it run for at least 0.2 s of simulated time (shown at the bottom left). Read the bias
   readouts on the left of each SCT copy: about 1.649 V.
3. Read the Vmax and Vmin probes to the right of each GPIO34 node and the three scopes at the
   bottom. Expected: a1 3.06 / 0.24 V, a2 2.33 / 0.97 V, a3 2.27 / 1.03 V.
4. Mains: the GPIO16 readout shows 3.00 V. Click the switch under the 5 V rail: 0 V.
5. Door: the GPIO15 readout shows 0 V (reed closed). Click the switch: 3.3 V.
6. 1-Wire: the GPIO4 readout shows 3.3 V. Click the switch: 0 V. Hover over the 4.7 kΩ resistor:
   about 0.70 mA.
7. Record the readings and a screenshot as `firmware/circuit/circuitjs_check.png`
   (TODO (team)). If a reading differs from the table by more than a few mV, check the element
   line in the text file against the table above before changing any value.
