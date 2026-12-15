"""Outils communs aux tests : rapport type, dépôt en mémoire, temps réel factice."""

from __future__ import annotations

import copy
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from orca_fog.alerts import Alert
from orca_fog.commands import Command
from orca_fog.messages import EdgeAlert, Measurement, Report
from orca_fog.repository import LatestValue, StoredReport, TankState

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "docs" / "contracts" / "rapport-de-bassin.schema.json"
TANKS = ROOT / "config" / "tanks.yaml"

T0 = datetime(2026, 12, 1, 13, 0, tzinfo=UTC)
"""Début de la première fenêtre des rapports de test (temps simulé)."""
BOOT = uuid.UUID("5b0b3c1e-8a52-4a6f-9d39-0f5f4c7b2a10")
WINDOW = timedelta(minutes=5)


def iso(ts: datetime) -> str:
    return ts.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def report_doc(
    seq: int = 1, tank: str = "a1", boot: uuid.UUID = BOOT, start: datetime | None = None
) -> dict[str, Any]:
    """Rapport conforme au schéma ; la fenêtre `seq` commence à T0 + (seq − 1) × 5 min."""
    start = start or T0 + (seq - 1) * WINDOW
    return {
        "schema_version": 1,
        "identity": {
            "site": "parc-nice",
            "tank": tank,
            "config_version": 0,
            "seq": seq,
            "boot_id": str(boot),
        },
        "window": {"start": iso(start), "end": iso(start + WINDOW), "clock_synced": True},
        "aggregates": {
            "temperature_c": {
                "mean": 26.1,
                "min": 26,
                "max": 26.2,
                "std": 0.05,
                "n_valid": 5,
                "n_rejected": 0,
                "quality": "VALIDE",
            },
            "ph": {
                "mean": None,
                "min": None,
                "max": None,
                "std": None,
                "n_valid": 0,
                "n_rejected": 5,
                "quality": "INVALIDE",
                "reason": "Absence de réponse Modbus de la sonde S03",
            },
        },
        "state": {"level": "NOMINAL", "degraded": True},
        "diagnostics": [{"device": "S03", "status": "DEFAILLANT"}],
        "local_model": {},
        "commands": [],
    }


def payload(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc).encode()


def topic(tank: str = "a1", kind: str = "report") -> str:
    return f"orca/parc-nice/{tank}/{kind}"


class FakeRepository:
    """Dépôt en mémoire qui reproduit `INSERT … ON CONFLICT DO NOTHING` sur (tank, window_start)."""

    def __init__(self) -> None:
        self.inserted: list[Measurement] = []
        self.reports: dict[tuple[str, datetime], tuple[Report, datetime]] = {}
        self.alert_events: dict[tuple[str, str, datetime], uuid.UUID | None] = {}
        self.alerts: dict[uuid.UUID, Alert] = {}
        self.commands: dict[str, Command] = {}
        self.fail = False

    async def insert_measurement(self, m: Measurement) -> bool:
        if self.fail:
            raise OSError("base injoignable")
        self.inserted.append(m)
        return True

    async def latest_by_tank(self) -> list[TankState]:
        ts = datetime(2026, 12, 1, 13, 20, tzinfo=UTC)
        return [
            TankState("a1", "A", "Récif 1", {"temperature": LatestValue("S01", ts, 26.12, "°C")}),
            TankState("a2", "A", "Récif 2"),
        ]

    async def insert_report(self, r: Report, received_at: datetime) -> bool:
        if self.fail:
            raise OSError("base injoignable")
        key = (r.tank, r.window_start)
        if key in self.reports:
            return False
        self.reports[key] = (r, received_at)
        return True

    async def stored_identity(
        self, tank: str, window_start: datetime
    ) -> tuple[int, uuid.UUID] | None:
        stored = self.reports.get((tank, window_start))
        return None if stored is None else (stored[0].seq, stored[0].boot_id)

    async def latest_reports(self) -> list[StoredReport]:
        latest: dict[str, tuple[Report, datetime]] = {}
        for (tank, start), (r, received) in sorted(self.reports.items()):
            if tank not in latest or start > latest[tank][0].window_start:
                latest[tank] = (r, received)
        return [
            StoredReport(
                tank=r.tank,
                window_start=r.window_start,
                received_at=received,
                seq=r.seq,
                boot_id=r.boot_id,
                boots={x.boot_id for x, _ in self.reports.values() if x.tank == r.tank},
                document=copy.deepcopy(r.document),
            )
            for r, received in latest.values()
        ]

    async def insert_alert_event(self, a: EdgeAlert, received_at: datetime) -> bool:
        key = (a.tank, a.cause, a.timestamp)
        if key in self.alert_events:
            return False
        self.alert_events[key] = None
        return True

    async def link_alert_event(self, a: EdgeAlert, alert_id: uuid.UUID) -> None:
        self.alert_events[(a.tank, a.cause, a.timestamp)] = alert_id

    async def save_alert(self, alert: Alert) -> None:
        if self.fail:
            raise OSError("base injoignable")
        open_same_cause = [
            x
            for x in self.alerts.values()
            if (x.tank, x.cause) == (alert.tank, alert.cause)
            and x.status != "CLOSE"
            and x.id != alert.id
        ]
        # Index unique partiel de la migration 003 : une cause = une alerte non close.
        assert alert.status == "CLOSE" or not open_same_cause, "deux alertes pour une cause"
        self.alerts[alert.id] = copy.deepcopy(alert)

    async def open_alerts(self) -> list[Alert]:
        return [copy.deepcopy(a) for a in self.alerts.values() if a.status != "CLOSE"]

    async def list_alerts(
        self, statuses: list[str] | None, tank: str | None, limit: int
    ) -> list[Alert]:
        found = [
            copy.deepcopy(a)
            for a in self.alerts.values()
            if (statuses is None or a.status in statuses) and (tank is None or a.tank == tank)
        ]
        return sorted(found, key=lambda a: a.opened_at, reverse=True)[:limit]

    async def insert_command(self, c: Command) -> None:
        if self.fail:
            raise OSError("base injoignable")
        assert c.id not in self.commands
        self.commands[c.id] = copy.deepcopy(c)

    async def update_command(self, c: Command) -> None:
        self.commands[c.id] = copy.deepcopy(c)

    async def get_command(self, command_id: str) -> Command | None:
        c = self.commands.get(command_id)
        return copy.deepcopy(c)

    async def pending_commands(self) -> list[Command]:
        return [copy.deepcopy(c) for c in self.commands.values() if c.status == "pending"]

    async def list_commands(self, tank: str, limit: int) -> list[Command]:
        found = [copy.deepcopy(c) for c in self.commands.values() if c.tank == tank]
        return sorted(found, key=lambda c: c.issued_at, reverse=True)[:limit]


class FakePublisher:
    """Broker factice : garde les messages publiés."""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any], int]] = []
        self.fail = False

    async def publish(self, topic: str, payload: bytes, qos: int) -> None:
        if self.fail:
            raise ConnectionError("broker injoignable")
        self.published.append((topic, json.loads(payload), qos))


class FakeTime:
    """Temps réel factice, en secondes Unix, avancé à la main."""

    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now
