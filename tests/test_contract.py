"""Validate the interface-contract examples against their JSON Schemas."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema
import pytest

DOCS = Path(__file__).resolve().parents[1] / "docs"

PAIRS = [
    ("sensors.json", "sensors.json"),
    ("data.json", "data.json"),
    ("event.json", "event.json"),
    ("alert_power_cut.json", "alert.json"),
    ("alert_door_alarm.json", "alert.json"),
    ("alert_maintenance.json", "alert.json"),
    ("state.json", "state.json"),
]


def _load(path: Path) -> dict:
    """Read a JSON file as UTF-8."""
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("example,schema", PAIRS)
def test_example_matches_schema(example: str, schema: str) -> None:
    """Every example validates against its schema (and the schema is valid)."""
    sch = _load(DOCS / "schemas" / schema)
    jsonschema.Draft202012Validator.check_schema(sch)
    jsonschema.validate(_load(DOCS / "examples" / example), sch)


def test_alert_with_unknown_type_is_rejected() -> None:
    """An alert whose type is not in the vocabulary fails validation."""
    sch = _load(DOCS / "schemas" / "alert.json")
    bad = copy.deepcopy(_load(DOCS / "examples" / "alert_power_cut.json"))
    bad["type"] = "door_closed"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, sch)


@pytest.mark.parametrize("example,schema", [("sensors.json", "sensors.json"),
                                            ("data.json", "data.json")])
def test_optional_ambient_t_out(example: str, schema: str) -> None:
    """T_out (4th DS18B20, ambient) is optional and must be a number when present (v1.2)."""
    sch = _load(DOCS / "schemas" / schema)
    msg = _load(DOCS / "examples" / example)
    assert "T_out" not in sch["required"]
    jsonschema.validate({**msg, "T_out": 28.7}, sch)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**msg, "T_out": "28.7"}, sch)
