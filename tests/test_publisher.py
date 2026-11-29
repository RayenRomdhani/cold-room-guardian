"""Digital-twin MQTT publisher (``scripts/twin_publisher.py``)."""
from __future__ import annotations

import importlib.util
import json
import logging
from pathlib import Path
from types import ModuleType

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "docs" / "schemas" / "sensors.json").read_text(encoding="utf-8"))


def _publisher() -> ModuleType:
    """Import ``scripts/twin_publisher.py`` (the scripts folder is not a package)."""
    spec = importlib.util.spec_from_file_location("twin_publisher",
                                                  ROOT / "scripts" / "twin_publisher.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("twin", ["v2", "v1"])
def test_publisher_dry_run_schema(twin: str, capsys: pytest.CaptureFixture[str]) -> None:
    """The first 5 dry-run messages validate against docs/schemas/sensors.json."""
    code = _publisher().main(["--scenario", "power_cut", "--pcm", "3", "--speed", "0",
                              "--twin", twin, "--dry-run", "--max-messages", "5"])
    assert code == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert len(lines) == 5
    for line in lines:
        msg = json.loads(line)
        jsonschema.validate(msg, SCHEMA)
        assert set(msg) == {"t", "T_room", "T_evap", "T_cond", "door_open", "current_A",
                            "mains_ok", "T_out"}


def test_publisher_broker_down_does_not_crash(caplog: pytest.LogCaptureFixture) -> None:
    """An unreachable broker with ``--max-retries 1`` exits 0 with a warning."""
    with caplog.at_level(logging.WARNING):
        code = _publisher().main(["--scenario", "power_cut", "--pcm", "3", "--speed", "0",
                                  "--host", "127.0.0.1", "--port", "1", "--max-retries", "1",
                                  "--max-messages", "5"])
    assert code == 0
    assert any(r.levelno == logging.WARNING for r in caplog.records)
