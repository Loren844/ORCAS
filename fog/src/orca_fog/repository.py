"""Accès à TimescaleDB (schéma de fog/migrations/)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import asyncpg

from orca_fog.alerts import Alert
from orca_fog.commands import Command
from orca_fog.messages import EdgeAlert, Measurement, Report
from orca_fog.tanks import Park


@dataclass(frozen=True)
class LatestValue:
    sensor: str
    timestamp: datetime
    value: float | None
    unit: str


@dataclass
class TankState:
    """Un bassin et la dernière mesure de chacune de ses grandeurs."""

    id: str
    profile: str
    label: str | None
    measurements: dict[str, LatestValue] = field(default_factory=dict)


@dataclass(frozen=True)
class StoredReport:
    """Dernier rapport d'un bassin relu en base au démarrage du fog."""

    tank: str
    window_start: datetime
    received_at: datetime
    seq: int
    boot_id: UUID
    boots: set[UUID]
    """Tous les démarrages du contrôleur connus en base."""
    document: dict[str, Any]


class Repository(Protocol):
    async def insert_measurement(self, m: Measurement) -> bool: ...
    async def latest_by_tank(self) -> list[TankState]: ...
    async def insert_report(self, r: Report, received_at: datetime) -> bool: ...
    async def stored_identity(
        self, tank: str, window_start: datetime
    ) -> tuple[int, UUID] | None: ...
    async def latest_reports(self) -> list[StoredReport]: ...
    async def insert_alert_event(self, a: EdgeAlert, received_at: datetime) -> bool: ...
    async def link_alert_event(self, a: EdgeAlert, alert_id: UUID) -> None: ...
    async def save_alert(self, alert: Alert) -> None: ...
    async def open_alerts(self) -> list[Alert]: ...
    async def list_alerts(
        self, statuses: list[str] | None, tank: str | None, limit: int
    ) -> list[Alert]: ...
    async def insert_command(self, c: Command) -> None: ...
    async def update_command(self, c: Command) -> None: ...
    async def get_command(self, command_id: str) -> Command | None: ...
    async def pending_commands(self) -> list[Command]: ...
    async def list_commands(self, tank: str, limit: int) -> list[Command]: ...


# Clé primaire (tank, sensor, ts) : un message rejoué par l'edge est sans effet.
INSERT_MEASUREMENT = """
INSERT INTO measurement (tank, sensor, ts, quantity, value, unit)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT DO NOTHING
"""

# Clé primaire (tank, window_start) : un rapport rejoué est sans effet.
INSERT_REPORT = """
INSERT INTO tank_report (
    tank, window_start, window_end, received_at, site, schema_version, config_version,
    clock_synced, state_level, degraded, mode, report, seq, boot_id
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb, $13, $14)
ON CONFLICT DO NOTHING
"""

# Bloc `aggregates` du rapport, une ligne par grandeur ; écrit seulement avec un nouveau rapport.
INSERT_AGG = """
INSERT INTO measurement_agg (
    tank, quantity, window_start, received_at, mean, min, max, std, n_valid, n_rejected,
    quality, reason
)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
ON CONFLICT DO NOTHING
"""

STORED_IDENTITY = "SELECT seq, boot_id FROM tank_report WHERE tank = $1 AND window_start = $2"

# Rapport le plus récent (en temps de mesure) de chaque bassin, avec ses démarrages connus.
LATEST_REPORTS = """
SELECT DISTINCT ON (r.tank)
    r.tank, r.window_start, r.received_at, r.seq, r.boot_id, r.report::text AS report,
    b.boots
FROM tank_report r
JOIN (
    SELECT tank, array_agg(DISTINCT boot_id) AS boots FROM tank_report GROUP BY tank
) b ON b.tank = r.tank
ORDER BY r.tank, r.window_start DESC
"""

# Journal des alertes de l'edge ; clé d'idempotence (tank, type, ts), `type` portant la cause.
INSERT_ALERT_EVENT = """
INSERT INTO alert_event (tank, type, ts, severity, active, detail, received_at)
VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7)
ON CONFLICT DO NOTHING
"""

LINK_ALERT_EVENT = "UPDATE alert_event SET alert_id = $4 WHERE tank = $1 AND type = $2 AND ts = $3"

ALERT_COLUMNS = """
id, tank, cause, source, severity, status, message, detail, opened_at, last_seen_at,
last_emitted_at, occurrences, resolved_at, acknowledged_at, acknowledged_by, closed_at
"""

SAVE_ALERT = f"""
INSERT INTO alert ({ALERT_COLUMNS})
VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9, $10, $11, $12, $13, $14, $15, $16)
ON CONFLICT (id) DO UPDATE SET
    severity = EXCLUDED.severity, status = EXCLUDED.status, message = EXCLUDED.message,
    detail = EXCLUDED.detail, last_seen_at = EXCLUDED.last_seen_at,
    last_emitted_at = EXCLUDED.last_emitted_at, occurrences = EXCLUDED.occurrences,
    resolved_at = EXCLUDED.resolved_at, acknowledged_at = EXCLUDED.acknowledged_at,
    acknowledged_by = EXCLUDED.acknowledged_by, closed_at = EXCLUDED.closed_at
"""

OPEN_ALERTS = f"""
SELECT {ALERT_COLUMNS}, detail::text AS detail_json FROM alert WHERE status <> 'CLOSE'
"""

LIST_ALERTS = f"""
SELECT {ALERT_COLUMNS}, detail::text AS detail_json FROM alert
WHERE ($1::text[] IS NULL OR status = ANY($1)) AND ($2::text IS NULL OR tank = $2)
ORDER BY opened_at DESC
LIMIT $3
"""

COMMAND_COLUMNS = """
id, tank, actuator, mode, value::text AS value_json, requested_by, issued_at, ttl_s, status,
result, reason, applied_value::text AS applied_json, acked_at
"""

INSERT_COMMAND = """
INSERT INTO command (id, tank, actuator, mode, value, requested_by, issued_at, ttl_s, status)
VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8, $9)
"""

UPDATE_COMMAND = """
UPDATE command
SET status = $2, result = $3, reason = $4, applied_value = $5::jsonb, acked_at = $6
WHERE id = $1
"""

GET_COMMAND = f"SELECT {COMMAND_COLUMNS} FROM command WHERE id = $1"
PENDING_COMMANDS = f"SELECT {COMMAND_COLUMNS} FROM command WHERE status = 'pending'"
LIST_COMMANDS = f"""
SELECT {COMMAND_COLUMNS} FROM command WHERE tank = $1 ORDER BY issued_at DESC LIMIT $2
"""

UPSERT_TANK = """
INSERT INTO tank (id, site, profile_id, label)
VALUES ($1, $2, $3, $4)
ON CONFLICT (id) DO UPDATE
SET site = EXCLUDED.site, profile_id = EXCLUDED.profile_id, label = EXCLUDED.label
"""

# Tous les bassins déclarés, même sans mesure (LEFT JOIN), avec la dernière valeur de chaque
# grandeur. Parcourt toute la table `measurement` : suffisant pour la v0 ; à remplacer par les
# agrégats ou un index (tank, quantity, ts DESC) quand l'historique grossira.
LATEST_BY_TANK = """
SELECT t.id, t.profile_id, t.label, m.quantity, m.sensor, m.ts, m.value, m.unit
FROM tank t
LEFT JOIN (
    SELECT DISTINCT ON (tank, quantity) tank, quantity, sensor, ts, value, unit
    FROM measurement
    ORDER BY tank, quantity, ts DESC
) m ON m.tank = t.id
ORDER BY t.id, m.quantity
"""


class PgRepository:
    def __init__(self, pool: asyncpg.Pool, site: str = "") -> None:
        self._pool = pool
        self._site = site
        """Site du parc, que la table `command` ne stocke pas (un fog = un parc)."""

    async def sync_tanks(self, park: Park) -> None:
        """Insère ou met à jour les bassins de config/tanks.yaml."""
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.executemany(
                UPSERT_TANK, [(t.id, park.site, t.profile, t.label) for t in park.tanks]
            )

    async def insert_measurement(self, m: Measurement) -> bool:
        status = await self._pool.execute(
            INSERT_MEASUREMENT, m.tank, m.sensor, m.timestamp, m.quantity, m.value, m.unit
        )
        return status == "INSERT 0 1"

    async def latest_by_tank(self) -> list[TankState]:
        rows = await self._pool.fetch(LATEST_BY_TANK)
        tanks: dict[str, TankState] = {}
        for r in rows:
            tank = tanks.setdefault(r["id"], TankState(r["id"], r["profile_id"], r["label"]))
            if r["quantity"] is not None:
                tank.measurements[r["quantity"]] = LatestValue(
                    sensor=r["sensor"], timestamp=r["ts"], value=r["value"], unit=r["unit"]
                )
        return list(tanks.values())

    async def insert_report(self, r: Report, received_at: datetime) -> bool:
        """Écrit le rapport et ses agrégats dans une transaction ; `False` si déjà en base."""
        async with self._pool.acquire() as conn, conn.transaction():
            status = await conn.execute(
                INSERT_REPORT,
                r.tank,
                r.window_start,
                r.window_end,
                received_at,
                r.site,
                r.document["schema_version"],
                r.config_version,
                r.clock_synced,
                r.state_level,
                r.degraded,
                r.mode,
                json.dumps(r.document, ensure_ascii=False),
                r.seq,
                r.boot_id,
            )
            if status != "INSERT 0 1":
                return False
            await conn.executemany(
                INSERT_AGG,
                [
                    (
                        r.tank,
                        quantity,
                        r.window_start,
                        received_at,
                        _float(a["mean"]),
                        _float(a["min"]),
                        _float(a["max"]),
                        _float(a["std"]),
                        a["n_valid"],
                        a["n_rejected"],
                        a["quality"],
                        a.get("reason"),
                    )
                    for quantity, a in r.aggregates.items()
                ],
            )
            return True

    async def stored_identity(self, tank: str, window_start: datetime) -> tuple[int, UUID] | None:
        """`(seq, boot_id)` du rapport déjà en base pour cette clé d'idempotence, s'il existe."""
        row = await self._pool.fetchrow(STORED_IDENTITY, tank, window_start)
        return None if row is None else (row["seq"], row["boot_id"])

    async def latest_reports(self) -> list[StoredReport]:
        rows = await self._pool.fetch(LATEST_REPORTS)
        return [
            StoredReport(
                tank=r["tank"],
                window_start=r["window_start"],
                received_at=r["received_at"],
                seq=r["seq"],
                boot_id=r["boot_id"],
                boots=set(r["boots"]),
                document=json.loads(r["report"]),
            )
            for r in rows
        ]

    # -- Alertes -----------------------------------------------------------------------------

    async def insert_alert_event(self, a: EdgeAlert, received_at: datetime) -> bool:
        """Journalise une alerte de l'edge ; `False` si elle est déjà en base (rejeu)."""
        detail = {"subject": a.subject, "message": a.message, "detail": a.detail}
        status = await self._pool.execute(
            INSERT_ALERT_EVENT,
            a.tank,
            a.cause,
            a.timestamp,
            a.severity,
            a.active,
            json.dumps(detail, ensure_ascii=False),
            received_at,
        )
        return status == "INSERT 0 1"

    async def link_alert_event(self, a: EdgeAlert, alert_id: UUID) -> None:
        await self._pool.execute(LINK_ALERT_EVENT, a.tank, a.cause, a.timestamp, alert_id)

    async def save_alert(self, alert: Alert) -> None:
        await self._pool.execute(
            SAVE_ALERT,
            alert.id,
            alert.tank,
            alert.cause,
            alert.source,
            alert.severity,
            alert.status,
            alert.message,
            None if alert.detail is None else json.dumps(alert.detail, ensure_ascii=False),
            alert.opened_at,
            alert.last_seen_at,
            alert.last_emitted_at,
            alert.occurrences,
            alert.resolved_at,
            alert.acknowledged_at,
            alert.acknowledged_by,
            alert.closed_at,
        )

    async def open_alerts(self) -> list[Alert]:
        return [_alert(r) for r in await self._pool.fetch(OPEN_ALERTS)]

    async def list_alerts(
        self, statuses: list[str] | None, tank: str | None, limit: int
    ) -> list[Alert]:
        return [_alert(r) for r in await self._pool.fetch(LIST_ALERTS, statuses, tank, limit)]

    # -- Commandes ---------------------------------------------------------------------------

    async def insert_command(self, c: Command) -> None:
        await self._pool.execute(
            INSERT_COMMAND,
            c.id,
            c.tank,
            c.actuator,
            c.mode,
            json.dumps(c.value),
            c.requested_by,
            c.issued_at,
            c.ttl_s,
            c.status,
        )

    async def update_command(self, c: Command) -> None:
        result = c.status if c.status in ("accepted", "clipped", "refused") else None
        await self._pool.execute(
            UPDATE_COMMAND,
            c.id,
            c.status,
            result,
            c.reason,
            json.dumps(c.applied_value),
            c.acked_at,
        )

    async def get_command(self, command_id: str) -> Command | None:
        row = await self._pool.fetchrow(GET_COMMAND, command_id)
        return None if row is None else self._command(row)

    async def pending_commands(self) -> list[Command]:
        return [self._command(r) for r in await self._pool.fetch(PENDING_COMMANDS)]

    async def list_commands(self, tank: str, limit: int) -> list[Command]:
        return [self._command(r) for r in await self._pool.fetch(LIST_COMMANDS, tank, limit)]

    def _command(self, r: asyncpg.Record) -> Command:
        return Command(
            id=r["id"],
            site=self._site,
            tank=r["tank"],
            actuator=r["actuator"],
            mode=r["mode"],
            value=_json(r["value_json"]),
            requested_by=r["requested_by"],
            issued_at=r["issued_at"],
            ttl_s=r["ttl_s"],
            status=r["status"],
            reason=r["reason"],
            applied_value=_json(r["applied_json"]),
            acked_at=r["acked_at"],
        )


def _alert(r: asyncpg.Record) -> Alert:
    return Alert(
        id=r["id"],
        tank=r["tank"],
        cause=r["cause"],
        source=r["source"],
        severity=r["severity"],
        status=r["status"],
        message=r["message"],
        detail=_json(r["detail_json"]),
        opened_at=r["opened_at"],
        last_seen_at=r["last_seen_at"],
        last_emitted_at=r["last_emitted_at"],
        occurrences=r["occurrences"],
        resolved_at=r["resolved_at"],
        acknowledged_at=r["acknowledged_at"],
        acknowledged_by=r["acknowledged_by"],
        closed_at=r["closed_at"],
    )


def _json(text: str | None) -> Any:
    return None if text is None else json.loads(text)


def _float(value: float | int | None) -> float | None:
    """Le JSON peut porter un entier (`26`) là où la base attend un flottant."""
    return None if value is None else float(value)
