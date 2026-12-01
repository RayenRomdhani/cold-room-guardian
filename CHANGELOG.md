# Changelog

All notable changes to this project are recorded here. Versions follow [Semantic Versioning](https://semver.org/).

## 1.0.0, 2026-12-01

First complete release, submitted for the TSYP14 IEEE IAS Technical Challenge.

- **Digital twin v2** of a small walk-in room in a Tunis summer: air and product nodes, compressor power, defrost, probe quantisation; the team's v1 model kept as a legacy-exact reference.
- **Fault detection**: robust normal profile and rules for dirty condenser, refrigerant leak, door left open and power cut, compared with an Isolation Forest.
- **Food safe-time forecast** during a power cut, from a virtual food probe and an ambient probe, with a tested uncertainty range.
- **Ice packs (PCM)**: gain in safe time measured on the twin.
- **Staggered restart** of the compressors when the power returns.
- **Alerts and HACCP**: alert engine, Telegram bot and automatic daily HACCP log with CSV export.
- **Live web view** for the owner and an analyst dashboard, fed over MQTT.
- **Firmware** for the ESP32, run in Wokwi, with the analog front-end checked in CircuitJS.
- **Documentation**: technical report, analysis notebook, pitch slides and script, user manual, interface contract with JSON Schemas, audit and corrections log.
