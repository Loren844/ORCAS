import asyncio
import json

from fastapi.testclient import TestClient

from orca_fog.app import create_app
from orca_fog.ingest import handle_message
from orca_fog.settings import Settings
from support import FakePublisher, FakeRepository, payload, report_doc, topic


def client(repo: FakeRepository, settings: Settings) -> TestClient:
    return TestClient(create_app(settings, repository=repo))


def test_health(settings: Settings) -> None:
    with client(FakeRepository(), settings) as c:
        assert c.get("/health").json() == {"status": "ok"}


def test_tanks_derniere_mesure_et_bassin_vide(settings: Settings) -> None:
    with client(FakeRepository(), settings) as c:
        response = c.get("/tanks")
    assert response.status_code == 200
    assert response.json() == [
        {
            "id": "a1",
            "label": "Récif 1",
            "profile": "A",
            "measurements": {
                "temperature": {
                    "value": 26.12,
                    "unit": "°C",
                    "sensor": "S01",
                    "timestamp": "2026-12-01T13:20:00Z",
                }
            },
        },
        {"id": "a2", "label": "Récif 2", "profile": "A", "measurements": {}},
    ]


async def test_message_valide_ecrit_en_base() -> None:
    repo = FakeRepository()
    await handle_message(
        repo,
        "orca/parc-nice/a1/measurement/temperature",
        b'{"sensor":"S01","value":26.1,"unit":"\xc2\xb0C","timestamp":"2026-12-01T13:20:00Z"}',
    )
    assert [(m.tank, m.value) for m in repo.inserted] == [("a1", 26.1)]


async def test_message_invalide_ignore() -> None:
    repo = FakeRepository()
    await handle_message(repo, "orca/parc-nice/a1/measurement/temperature", b"{}")
    assert repo.inserted == []


async def test_erreur_de_base_ne_stoppe_pas_l_ingestion() -> None:
    repo = FakeRepository()
    repo.fail = True
    await handle_message(
        repo,
        "orca/parc-nice/a1/measurement/temperature",
        b'{"sensor":"S01","value":26.1,"unit":"C","timestamp":"2026-12-01T13:20:00Z"}',
    )


def test_websocket_snapshot_puis_rapport_et_presence(settings: Settings) -> None:
    with client(FakeRepository(), settings) as c, c.websocket_connect("/ws") as ws:
        live = c.app.state.live
        snapshot = ws.receive_json()
        assert snapshot["type"] == "snapshot"
        assert [t["id"] for t in snapshot["tanks"]] == ["a1", "a2", "b1", "b2", "c1", "c2"]

        c.portal.call(live.handle_report, topic(), payload(report_doc(seq=1)))
        message = ws.receive_json()
        assert (message["type"], message["tank"]) == ("presence", "a1")
        message = ws.receive_json()
        assert (message["type"], message["tank"]) == ("report", "a1")
        assert message["report"] == report_doc(seq=1)

        # Doublon : rien n'est diffusé ; le message suivant est la présence.
        c.portal.call(live.handle_report, topic(), payload(report_doc(seq=1)))
        c.portal.call(live.handle_presence, topic(kind="presence"), b'{"online": false}')
        message = ws.receive_json()
        assert (message["type"], message["online"], message["reason"]) == (
            "presence",
            False,
            "last_will",
        )


def test_websocket_deconnexion_libere_le_client(settings: Settings) -> None:
    with client(FakeRepository(), settings) as c:
        live = c.app.state.live
        with c.websocket_connect("/ws") as ws:
            ws.receive_json()
            assert live.client_count == 1
        # Le serveur voit la fermeture : un changement suivant ne trouve plus de client.
        c.portal.call(live.handle_presence, topic(kind="presence"), b'{"online": true}')
        for _ in range(100):
            if live.client_count == 0:
                break
            c.portal.call(asyncio.sleep, 0.01)
        assert live.client_count == 0


# -- Alertes et commandes (#15) ---------------------------------------------------------------


def alert_payload(minute: int = 0, active: bool = True) -> bytes:
    return json.dumps(
        {
            "type": "threshold",
            "subject": "temperature_c",
            "active": active,
            "timestamp": f"2026-12-01T13:{minute:02d}:00Z",
            "message": "Température haute",
        }
    ).encode()


ALERT_TOPIC = "orca/parc-nice/a1/alert/critique"


def test_liste_et_acquittement_des_alertes(settings: Settings) -> None:
    repo = FakeRepository()
    with client(repo, settings) as c:
        live = c.app.state.live
        c.portal.call(live.handle_alert, ALERT_TOPIC, alert_payload())
        c.portal.call(live.alerts.writer.flush)
        [alert] = c.get("/alerts").json()
        assert (alert["severity"], alert["status"], alert["cause"]) == (
            "critique",
            "OUVERTE",
            "threshold:temperature_c",
        )
        assert c.get("/alerts", params={"status": "CLOSE"}).json() == []
        assert c.get("/alerts", params={"tank": "a2"}).json() == []

        response = c.post(f"/alerts/{alert['id']}/ack", json={"by": "technicien"})
        assert response.status_code == 200
        assert response.json()["status"] == "ACQUITTEE"
        assert response.json()["acknowledged_by"] == "technicien"

        # Fin de la cause : l'alerte acquittée se ferme.
        c.portal.call(live.handle_alert, ALERT_TOPIC, alert_payload(10, active=False))
        c.portal.call(live.alerts.writer.flush)
        assert [a["status"] for a in c.get("/alerts").json()] == ["CLOSE"]
        assert c.post(f"/alerts/{alert['id']}/ack", json={"by": "x"}).status_code == 404


def test_acquittement_requiert_un_operateur(settings: Settings) -> None:
    with client(FakeRepository(), settings) as c:
        response = c.post("/alerts/6f1c2a7e-3b0d-4e55-9a8c-1d2e3f405162/ack", json={"by": ""})
        assert response.status_code == 422
        response = c.post("/alerts/6f1c2a7e-3b0d-4e55-9a8c-1d2e3f405162/ack", json={"by": "x"})
        assert response.status_code == 404


def test_commande_publiee_puis_resultat_pousse_sur_le_websocket(settings: Settings) -> None:
    broker = FakePublisher()
    app = create_app(settings, repository=FakeRepository(), publisher=broker)
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        live = c.app.state.live
        assert ws.receive_json()["type"] == "snapshot"
        response = c.post(
            "/tanks/a1/commands",
            json={"actuator": "A01", "mode": "MANUEL", "value": 29.0, "requested_by": "tech"},
        )
        assert response.status_code == 202
        command = response.json()
        assert command["status"] == "pending"
        assert command["ttl"] == 300
        [(published, message, _qos)] = broker.published
        assert published == "orca/parc-nice/a1/command/A01"
        assert message["id"] == command["id"]
        assert ws.receive_json()["command"]["status"] == "pending"

        ack = {"id": command["id"], "result": "clipped", "reason": "rampe", "value": 26.5}
        c.portal.call(live.handle_command_ack, "orca/parc-nice/a1/command/A01/ack", json.dumps(ack))
        pushed = ws.receive_json()
        assert pushed["type"] == "command"
        assert (pushed["command"]["status"], pushed["command"]["applied_value"]) == (
            "clipped",
            26.5,
        )
        c.portal.call(live.commands.writer.flush)
        assert c.get(f"/commands/{command['id']}").json()["status"] == "clipped"
        assert [x["id"] for x in c.get("/tanks/a1/commands").json()] == [command["id"]]


def test_commande_invalide(settings: Settings) -> None:
    app = create_app(settings, repository=FakeRepository(), publisher=FakePublisher())
    with TestClient(app) as c:
        base = {"actuator": "A01", "mode": "MANUEL", "value": 27.0, "requested_by": "tech"}
        assert c.post("/tanks/zz/commands", json=base).status_code == 404
        assert c.post("/tanks/a1/commands", json={**base, "actuator": "A09"}).status_code == 422
        assert c.post("/tanks/a1/commands", json={**base, "value": None}).status_code == 422
        assert c.post("/tanks/a1/commands", json={**base, "mode": "AUTO"}).status_code == 422
        assert c.post("/tanks/a1/commands", json={**base, "ttl": 0}).status_code == 422
        auto = {**base, "mode": "AUTO", "value": None}
        assert c.post("/tanks/a1/commands", json=auto).status_code == 202
        assert c.get("/commands/inconnue").status_code == 404
        assert c.get("/tanks/zz/commands").status_code == 404


def test_commande_sans_broker(settings: Settings) -> None:
    with client(FakeRepository(), settings) as c:
        response = c.post(
            "/tanks/a1/commands",
            json={"actuator": "A03", "mode": "MANUEL", "value": True, "requested_by": "tech"},
        )
        assert response.status_code == 503
