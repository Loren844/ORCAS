from datetime import UTC, datetime

from fastapi.testclient import TestClient

from orca_fog.app import create_app
from orca_fog.ingest import handle_message
from orca_fog.messages import Measurement
from orca_fog.repository import LatestValue, TankState
from orca_fog.settings import Settings

TS = datetime(2026, 12, 1, 13, 20, tzinfo=UTC)


class FakeRepository:
    def __init__(self) -> None:
        self.inserted: list[Measurement] = []
        self.fail = False

    async def insert_measurement(self, m: Measurement) -> bool:
        if self.fail:
            raise OSError("base injoignable")
        self.inserted.append(m)
        return True

    async def latest_by_tank(self) -> list[TankState]:
        return [
            TankState("a1", "A", "Récif 1", {"temperature": LatestValue("S01", TS, 26.12, "°C")}),
            TankState("a2", "A", "Récif 2"),
        ]


def client(repo: FakeRepository) -> TestClient:
    return TestClient(create_app(Settings(), repository=repo))


def test_health() -> None:
    with client(FakeRepository()) as c:
        assert c.get("/health").json() == {"status": "ok"}


def test_tanks_derniere_mesure_et_bassin_vide() -> None:
    with client(FakeRepository()) as c:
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
