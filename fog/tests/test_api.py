import asyncio

from fastapi.testclient import TestClient

from orca_fog.app import create_app
from orca_fog.ingest import handle_message
from orca_fog.settings import Settings
from support import FakeRepository, payload, report_doc, topic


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
