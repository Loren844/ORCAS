import json
from datetime import UTC, datetime

import pytest

from orca_fog.messages import MessageError, parse_measurement

TOPIC = "orca/parc-nice/a1/measurement/temperature"


def payload(**overrides: object) -> bytes:
    data = {"sensor": "S01", "value": 26.12, "unit": "°C", "timestamp": "2026-12-01T13:20:00.000Z"}
    data.update(overrides)
    return json.dumps({k: v for k, v in data.items() if v is not ...}).encode()


def test_mesure_valide() -> None:
    m = parse_measurement(TOPIC, payload())
    assert (m.site, m.tank, m.quantity, m.sensor) == ("parc-nice", "a1", "temperature", "S01")
    assert m.value == 26.12
    assert m.unit == "°C"
    assert m.timestamp == datetime(2026, 12, 1, 13, 20, tzinfo=UTC)


def test_sentinelle_conservee_en_null() -> None:
    assert parse_measurement(TOPIC, payload(value=None)).value is None


def test_entier_converti_en_flottant() -> None:
    assert parse_measurement(TOPIC, payload(value=26)).value == 26.0


@pytest.mark.parametrize(
    "topic",
    [
        "orca/parc-nice/a1/report",
        "orca/parc-nice/a1/measurement",
        "orca/parc-nice/a1/measurement/temperature/extra",
        "autre/parc-nice/a1/measurement/temperature",
        "orca//a1/measurement/temperature",
    ],
)
def test_topic_invalide(topic: str) -> None:
    with pytest.raises(MessageError):
        parse_measurement(topic, payload())


@pytest.mark.parametrize(
    "body",
    [
        b"pas du json",
        b"[1, 2]",
        b"\xff\xfe",
        payload(sensor=...),
        payload(sensor=""),
        payload(unit=...),
        payload(value=...),
        payload(value="26.1"),
        payload(value=True),
        payload(timestamp=...),
        payload(timestamp="hier"),
        payload(timestamp="2026-12-01T13:20:00"),
    ],
)
def test_charge_utile_invalide(body: bytes) -> None:
    with pytest.raises(MessageError):
        parse_measurement(TOPIC, body)
