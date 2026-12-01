# tests: pytest suite

Run the whole suite from the repository root with `python -m pytest -q`.
The slow end-to-end run can be skipped with `python -m pytest -m "not slow"`.

| Part | What it checks |
|---|---|
| `test_twin.py`, `test_twin_v2.py` | the two digital twins: v1 reproduces the team's original simulators, v2 physics and parity |
| `test_detection.py`, `test_safetime.py`, `test_evaluation.py`, `test_validation.py` | detection and safe time against the frozen legacy outputs, evaluation campaign, literature checks |
| `test_contract.py`, `test_io.py` | message schemas of `docs/schemas/` and the common CSV format |
| `test_dashboard.py`, `test_web_state.py`, `test_publisher.py` | dashboard, alert engine, Telegram bot (dry run), live web view, MQTT publisher |
| `test_ops.py` | staggered restart, impact table, contract alerts and the HACCP daily log |
| `test_readme.py`, `test_run_all.py`, `test_schematic.py`, `test_circuitjs_link.py` | README in sync with results, pipeline, schematic, CircuitJS link |
| `legacy/` | verbatim copies of the team's original scripts (see `docs/audit.md`) |
| `reference/` | their frozen outputs, rebuilt by `python scripts/make_reference.py` |
