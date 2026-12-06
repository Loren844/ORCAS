"""Accès à TimescaleDB (schéma de fog/migrations/)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

import asyncpg

from orca_fog.messages import Measurement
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


class Repository(Protocol):
    async def insert_measurement(self, m: Measurement) -> bool: ...
    async def latest_by_tank(self) -> list[TankState]: ...


# Clé primaire (tank, sensor, ts) : un message rejoué par l'edge est sans effet.
INSERT_MEASUREMENT = """
INSERT INTO measurement (tank, sensor, ts, quantity, value, unit)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT DO NOTHING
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
