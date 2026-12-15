import json
import uuid

import pytest

from orca_fog.messages import (
    MessageError,
    ReportValidator,
    parse_clock,
    parse_presence,
    parse_report,
)
from support import BOOT, T0, WINDOW, payload, report_doc, topic


def test_rapport_valide(validator: ReportValidator) -> None:
    r = parse_report(topic(), payload(report_doc(seq=3)), validator)
    assert (r.site, r.tank, r.seq, r.boot_id) == ("parc-nice", "a1", 3, BOOT)
    assert r.window_start == T0 + 2 * WINDOW
    assert r.window_end == T0 + 3 * WINDOW
    assert (r.state_level, r.degraded, r.mode, r.clock_synced) == ("NOMINAL", True, None, True)
    assert r.document == report_doc(seq=3)


def without(path: str) -> dict:
    doc = report_doc()
    *parents, key = path.split(".")
    target = doc
    for p in parents:
        target = target[p]
    del target[key]
    return doc


def changed(path: str, value: object) -> dict:
    doc = report_doc()
    *parents, key = path.split(".")
    target = doc
    for p in parents:
        target = target[p]
    target[key] = value
    return doc


@pytest.mark.parametrize(
    "doc",
    [
        without("identity.seq"),
        without("identity.boot_id"),
        without("aggregates.temperature_c.quality"),
        without("window"),
        changed("schema_version", 2),
        changed("identity.seq", 0),
        changed("identity.seq", "1"),
        changed("identity.boot_id", "pas-un-uuid"),
        changed("window.start", "hier"),
        changed("state.level", "PANIQUE"),
        changed("aggregates.ph.quality", "BONNE"),
    ],
)
def test_rapport_non_conforme_au_schema(validator: ReportValidator, doc: dict) -> None:
    with pytest.raises(MessageError, match="schéma"):
        parse_report(topic(), payload(doc), validator)


def test_identite_differente_du_topic(validator: ReportValidator) -> None:
    with pytest.raises(MessageError, match="identité"):
        parse_report(topic("a2"), payload(report_doc(tank="a1")), validator)


def test_fenetre_inversee(validator: ReportValidator) -> None:
    doc = report_doc()
    doc["window"]["start"], doc["window"]["end"] = doc["window"]["end"], doc["window"]["start"]
    with pytest.raises(MessageError, match="fenêtre"):
        parse_report(topic(), payload(doc), validator)


@pytest.mark.parametrize(
    "body",
    [
        b"pas du json",
        b"[]",
        b'{"schema_version": NaN}',
        payload(report_doc()).replace(b'"mean": 26.1', b'"mean": Infinity'),
    ],
)
def test_json_invalide(validator: ReportValidator, body: bytes) -> None:
    with pytest.raises(MessageError):
        parse_report(topic(), body, validator)


@pytest.mark.parametrize(
    "t", ["orca/parc-nice/a1/status", "orca/parc-nice/report", "orca//a1/report"]
)
def test_topic_de_rapport_invalide(validator: ReportValidator, t: str) -> None:
    with pytest.raises(MessageError):
        parse_report(t, payload(report_doc()), validator)


def test_boot_id_en_majuscules_accepte(validator: ReportValidator) -> None:
    doc = changed("identity.boot_id", str(BOOT).upper())
    assert parse_report(topic(), payload(doc), validator).boot_id == BOOT


def test_presence() -> None:
    assert parse_presence(topic(kind="presence"), b'{"online": true}').online is True
    assert parse_presence(topic(kind="presence"), b'{"online": false}').online is False
    for body in (b"{}", b'{"online": 1}', b"true"):
        with pytest.raises(MessageError):
            parse_presence(topic(kind="presence"), body)


def test_horloge() -> None:
    clock = parse_clock(json.dumps({"real_epoch": 1000.0, "sim_epoch": 5000.0, "factor": 600}))
    assert clock.sim_now(1001.0).timestamp() == 5600.0
    for body in ({"real_epoch": 1, "sim_epoch": 2}, {"real_epoch": 1, "sim_epoch": 2, "factor": 0}):
        with pytest.raises(MessageError):
            parse_clock(json.dumps(body))


def test_uuid_aleatoire_valide(validator: ReportValidator) -> None:
    doc = changed("identity.boot_id", str(uuid.uuid4()))
    parse_report(topic(), payload(doc), validator)
