# scripts: command-line entry points

Run every script from the repository root, inside the project's virtual environment.

| Script | What it does |
|---|---|
| `run_all.py` | regenerates every figure, table and `results/key_numbers.json` (`--quick` for a short run) |
| `make_readme_table.py` | writes the generated blocks of `README.md` (`--check` only checks they are in sync) |
| `twin_publisher.py` | streams the digital twin on MQTT for the live demo and the Wokwi TWIN mode |
| `build_report.py` | builds the technical report (`docs/report/`) from `report.md` |
| `make_schematic.py` | draws the ESP32 front-end schematic in `docs/figures/` |
| `circuitjs_link.py` | makes the CircuitJS share link of `firmware/circuit/` |
| `make_reference.py`, `make_samples.py` | rebuild the frozen legacy outputs in `tests/reference/` and the sample CSVs in `data/samples/` |

Example: `python scripts/run_all.py`, then `python scripts/make_readme_table.py`.
