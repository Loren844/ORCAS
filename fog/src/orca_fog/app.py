"""Application FastAPI du serveur de parc."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime

import anyio
import asyncpg
from anyio.abc import TaskGroup
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from orca_fog.ingest import run_ingest
from orca_fog.live import LivePark
from orca_fog.messages import ReportValidator
from orca_fog.repository import PgRepository, Repository
from orca_fog.settings import Settings
from orca_fog.tanks import load_park

log = logging.getLogger(__name__)


class MeasurementOut(BaseModel):
    value: float | None
    unit: str
    sensor: str
    timestamp: datetime


class TankOut(BaseModel):
    id: str
    label: str | None
    profile: str
    measurements: dict[str, MeasurementOut]
    """Dernière mesure par grandeur (`temperature`…) ; vide si le bassin n'a rien publié."""


def create_app(settings: Settings | None = None, repository: Repository | None = None) -> FastAPI:
    """Crée l'application.

    Sans `repository`, le démarrage ouvre la base, y charge les bassins, relit le dernier rapport
    de chacun, puis lance l'ingestion MQTT et la surveillance de présence. Les tests passent un
    `repository` factice : ni base ni broker, l'état temps réel (`app.state.live`) est piloté à
    la main.
    """
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        park = load_park(settings.tanks_file)
        validator = ReportValidator.from_file(settings.report_schema_file)
        if repository is not None:
            app.state.repository = repository
            app.state.live = LivePark(park, repository, validator)
            await app.state.live.restore()
            yield
            return

        pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=5)
        repo = PgRepository(pool)
        await repo.sync_tanks(park)
        log.info("%d bassins chargés depuis %s", len(park.tanks), settings.tanks_file)
        live = LivePark(park, repo, validator)
        await live.restore()
        app.state.repository = repo
        app.state.live = live
        tasks = [
            asyncio.create_task(run_ingest(settings, live), name="ingest"),
            asyncio.create_task(live.watch_timeouts(), name="presence"),
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await pool.close()

    app = FastAPI(title="ORCA : serveur de parc", version="0.1.0", lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/tanks")
    async def list_tanks(request: Request) -> list[TankOut]:
        """Bassins du parc avec la dernière mesure de chaque grandeur."""
        repo: Repository = request.app.state.repository
        return [
            TankOut(
                id=t.id,
                label=t.label,
                profile=t.profile,
                measurements={
                    q: MeasurementOut(
                        value=v.value, unit=v.unit, sensor=v.sensor, timestamp=v.timestamp
                    )
                    for q, v in t.measurements.items()
                },
            )
            for t in await repo.latest_by_tank()
        ]

    @app.websocket("/ws")
    async def realtime(websocket: WebSocket) -> None:
        """Temps réel : `snapshot` à la connexion, puis `report` et `presence`
        (docs/contracts/fog-api.md)."""
        live: LivePark = websocket.app.state.live
        await websocket.accept()
        client = live.connect()

        async def send() -> None:
            while True:
                await websocket.send_json(await client.queue.get())

        async def receive() -> None:
            # Le client n'envoie rien d'utile : on lit pour détecter la déconnexion.
            with contextlib.suppress(WebSocketDisconnect):
                while True:
                    await websocket.receive_text()

        async def first_of(job: Callable[[], Awaitable[object]], group: TaskGroup) -> None:
            await job()
            group.cancel_scope.cancel()

        # Groupe anyio plutôt que des tâches asyncio nues : l'annulation venue du serveur
        # (déconnexion, arrêt) traverse alors proprement le gestionnaire, sans être
        # redélivrée pendant le nettoyage.
        try:
            async with anyio.create_task_group() as group:
                for job in (send, receive, client.overflow.wait):
                    group.start_soon(first_of, job, group)
        finally:
            live.disconnect(client)
        if client.overflow.is_set():
            with contextlib.suppress(Exception):
                await websocket.close(code=1013)

    return app
