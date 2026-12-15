"""Accès à TimescaleDB (schéma de fog/migrations/)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import asyncpg

from orca_fog.messages import Measurement, Report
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
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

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


def _float(value: float | int | None) -> float | None:
    """Le JSON peut porter un entier (`26`) là où la base attend un flottant."""
    return None if value is None else float(value)
