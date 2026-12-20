"""Commandes (F3) : publication, réponse de l'edge, expiration ; alertes de l'edge (F2)."""

from __future__ import annotations

import json
from datetime import timedelta

import aiomqtt
import pytest

from orca_fog.ingest import dispatch
from orca_fog.live import LivePark
from orca_fog.messages import ReportValidator
from orca_fog.tanks import load_park
from support import (
    T0,
    TANKS,
    WINDOW,
    FakePublisher,
    FakeRepository,
    FakeTime,
    payload,
    report_doc,
    topic,
)

FACTOR = 60
NOW = T0 + timedelta(minutes=20)
"""Temps simulé au début de chaque test."""


@pytest.fixture
def time() -> FakeTime:
    return FakeTime()


@pytest.fixture
def repo() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def broker() -> FakePublisher:
    return FakePublisher()


@pytest.fixture
def live(repo, broker, validator: ReportValidator, time: FakeTime) -> LivePark:
    park = LivePark(load_park(TANKS), repo, validator, real_time=time, publisher=broker)
    park.handle_clock(
        json.dumps(
            {"real_epoch": time.now, "sim_epoch": NOW.timestamp(), "factor": FACTOR}
        ).encode()
    )
    return park


def advance(time: FakeTime, sim: timedelta) -> None:
    time.now += sim.total_seconds() / FACTOR


def listen(live: LivePark):
    client = live.connect()
    client.queue.get_nowait()  # snapshot

    def received(kind: str) -> list[dict]:
        out = []
        while not client.queue.empty():
            message = client.queue.get_nowait()
            if message["type"] == kind:
                out.append(message)
        return out

    return received


def ack(command_id: str, result: str = "accepted", **extra) -> bytes:
    return json.dumps({"id": command_id, "result": result, **extra}).encode()


ACK_TOPIC = "orca/parc-nice/a1/command/A01/ack"


# -- Commandes -------------------------------------------------------------------------------


async def test_commande_publiee_avec_issued_at_et_ttl(live: LivePark, broker, repo) -> None:
    command = await live.commands.issue("a1", "A01", "MANUEL", 27.0, "technicien", 120)
    [(published_topic, message, qos)] = broker.published
    assert published_topic == "orca/parc-nice/a1/command/A01"
    assert qos == 2
    assert message == {
        "id": command.id,
        "mode": "MANUEL",
        "value": 27.0,
        "requested_by": "technicien",
        "issued_at": "2026-12-01T13:20:00.000Z",
        "ttl": 120,
    }
    assert command.status == "pending"
    assert command.expires_at == NOW + timedelta(seconds=120)
    assert repo.commands[command.id].status == "pending"


async def test_identifiants_uniques(live: LivePark) -> None:
    a = await live.commands.issue("a1", "A03", "MANUEL", True, "tech")
    b = await live.commands.issue("a1", "A03", "MANUEL", True, "tech")
    assert a.id != b.id


async def test_reponse_de_l_edge_diffusee(live: LivePark, repo, time) -> None:
    received = listen(live)
    command = await live.commands.issue("a1", "A01", "MANUEL", 29.0, "tech")
    advance(time, timedelta(seconds=30))
    await dispatch(
        live,
        aiomqtt.Topic(ACK_TOPIC),
        ack(command.id, "clipped", reason="rampe ΔT ≤ 0,5 °C/h", value=26.5),
    )
    await live.commands.writer.flush()
    updates = [m["command"] for m in received("command")]
    assert [u["status"] for u in updates] == ["pending", "clipped"]
    assert updates[-1]["reason"] == "rampe ΔT ≤ 0,5 °C/h"
    assert updates[-1]["applied_value"] == 26.5
    assert updates[-1]["acked_at"] == "2026-12-01T13:20:30.000Z"
    assert repo.commands[command.id].status == "clipped"


async def test_reponse_en_double_ignoree(live: LivePark) -> None:
    received = listen(live)
    command = await live.commands.issue("a1", "A01", "MANUEL", 27.0, "tech")
    await live.handle_command_ack(ACK_TOPIC, ack(command.id))
    await live.handle_command_ack(ACK_TOPIC, ack(command.id, "refused", reason="duplicate"))
    assert [m["command"]["status"] for m in received("command")] == ["pending", "accepted"]


async def test_reponse_d_un_autre_actionneur_ignoree(live: LivePark) -> None:
    command = await live.commands.issue("a1", "A01", "MANUEL", 27.0, "tech")
    await live.handle_command_ack("orca/parc-nice/a1/command/A03/ack", ack(command.id))
    assert (await live.commands.get(command.id)).status == "pending"


async def test_reponse_a_une_commande_inconnue_ignoree(live: LivePark) -> None:
    await live.handle_command_ack(ACK_TOPIC, ack("inconnue"))
    await live.handle_command_ack(ACK_TOPIC, b"{}")


async def test_expiration_sans_reponse(live: LivePark, time: FakeTime) -> None:
    received = listen(live)
    command = await live.commands.issue("a1", "A01", "MANUEL", 27.0, "tech", 60)
    advance(time, timedelta(seconds=59))
    live.commands.check_expirations()
    assert command.status == "pending"
    advance(time, timedelta(seconds=1))
    live.commands.check_expirations()
    assert command.status == "expired"
    assert [m["command"]["status"] for m in received("command")] == ["pending", "expired"]


async def test_reponse_apres_expiration_enregistree(live: LivePark, time: FakeTime) -> None:
    command = await live.commands.issue("a1", "A01", "MANUEL", 27.0, "tech", 60)
    advance(time, timedelta(seconds=90))
    live.commands.check_expirations()
    await live.handle_command_ack(ACK_TOPIC, ack(command.id, "refused", reason="expired"))
    stored = await live.commands.get(command.id)
    assert (stored.status, stored.reason) == ("refused", "expired")


async def test_broker_injoignable(live: LivePark, broker, repo) -> None:
    from orca_fog.commands import PublishError

    broker.fail = True
    with pytest.raises(PublishError):
        await live.commands.issue("a1", "A01", "MANUEL", 27.0, "tech")
    await live.commands.writer.flush()
    [stored] = repo.commands.values()
    assert stored.status == "failed"
    live.commands.check_expirations()  # une commande non publiée n'expire pas


async def test_commandes_en_attente_relues_au_demarrage(
    live: LivePark, repo, broker, validator, time
) -> None:
    command = await live.commands.issue("a1", "A01", "MANUEL", 27.0, "tech")
    await live.commands.writer.flush()
    restarted = LivePark(load_park(TANKS), repo, validator, real_time=time, publisher=broker)
    restarted.clock = live.clock
    await restarted.restore()
    await restarted.handle_command_ack(ACK_TOPIC, ack(command.id))
    await restarted.commands.writer.flush()
    assert repo.commands[command.id].status == "accepted"


# -- Alertes de l'edge et alertes déduites ---------------------------------------------------


def edge_alert(minute: int, active: bool = True, **extra) -> bytes:
    return json.dumps(
        {
            "type": "threshold",
            "subject": "temperature_c",
            "active": active,
            "timestamp": (T0 + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z"),
            "message": "Température haute",
            **extra,
        }
    ).encode()


async def test_alerte_edge_rejouee_une_seule_fois(live: LivePark, repo) -> None:
    alert_topic = aiomqtt.Topic("orca/parc-nice/a1/alert/critique")
    for _ in range(3):  # QoS 1 + tampon de l'edge : le même message peut arriver plusieurs fois
        await dispatch(live, alert_topic, edge_alert(0))
    await dispatch(live, alert_topic, edge_alert(5))
    [alert] = live.alerts.open_alerts()
    assert (alert.cause, alert.severity, alert.source) == (
        "threshold:temperature_c",
        "critique",
        "edge",
    )
    assert alert.occurrences == 2
    await live.alerts.writer.flush()
    assert len(repo.alert_events) == 2
    assert set(repo.alert_events.values()) == {alert.id}


async def test_fin_d_alerte_edge(live: LivePark) -> None:
    alert_topic = "orca/parc-nice/a1/alert/critique"
    await live.handle_alert(alert_topic, edge_alert(0))
    await live.handle_alert(alert_topic, edge_alert(10, active=False))
    [alert] = live.alerts.open_alerts()
    assert not alert.active
    assert alert.resolved_at == T0 + timedelta(minutes=10)


async def test_alerte_edge_invalide_ignoree(live: LivePark) -> None:
    await live.handle_alert("orca/parc-nice/a1/alert/grave", edge_alert(0))
    await live.handle_alert("orca/parc-nice/a1/alert/majeure", b'{"type": "x"}')
    assert live.alerts.open_alerts() == []


async def test_qualite_invalide_confirmee_sur_deux_rapports(live: LivePark) -> None:
    await live.handle_report(topic(), payload(report_doc(seq=1)))
    assert live.alerts.open_alerts() == []
    await live.handle_report(topic(), payload(report_doc(seq=2)))
    [alert] = live.alerts.open_alerts()
    assert (alert.cause, alert.severity) == ("quality:ph", "majeure")
    for seq in range(3, 8):
        await live.handle_report(topic(), payload(report_doc(seq=seq)))
    assert len(live.alerts.open_alerts()) == 1


async def test_rapport_rejoue_en_retard_ne_touche_pas_aux_alertes(live: LivePark) -> None:
    for seq in (1, 2):
        await live.handle_report(topic(), payload(report_doc(seq=seq)))
    good = report_doc(seq=5)
    good["aggregates"]["ph"] = dict(good["aggregates"]["temperature_c"])
    await live.handle_report(topic(), payload(good))
    [alert] = live.alerts.open_alerts()
    assert not alert.active
    # Rapport seq 3, reçu après le 5 : historisé, mais ne réactive pas la cause.
    await live.handle_report(topic(), payload(report_doc(seq=3)))
    assert not alert.active


async def test_hors_ligne_ouvre_une_alerte_et_retour_la_resout(live: LivePark, time) -> None:
    live.handle_presence(topic(kind="presence"), b'{"online": true}')
    live.handle_presence(topic(kind="presence"), b'{"online": false}')
    [alert] = live.alerts.open_alerts()
    assert (alert.cause, alert.severity, alert.active) == ("presence", "majeure", True)
    advance(time, WINDOW)
    live.handle_presence(topic(kind="presence"), b'{"online": true}')
    assert not alert.active


async def test_snapshot_porte_les_alertes_non_closes(live: LivePark) -> None:
    await live.handle_alert("orca/parc-nice/a1/alert/majeure", edge_alert(0))
    snapshot = live.snapshot()
    assert [a["cause"] for a in snapshot["alerts"]] == ["threshold:temperature_c"]
