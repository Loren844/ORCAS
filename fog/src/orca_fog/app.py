"""Application FastAPI du serveur de parc."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

import anyio
import asyncpg
from anyio.abc import TaskGroup
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, model_validator

from orca_fog.alerts import AlertNotFoundError
from orca_fog.commands import DEFAULT_TTL_S, Publisher, PublishError
from orca_fog.ingest import MqttPublisher, run_ingest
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


class AckIn(BaseModel):
    by: str = Field(min_length=1, max_length=100)
    """Opérateur qui acquitte."""


class CommandIn(BaseModel):
    actuator: Literal["A01", "A02", "A03", "A04", "A05", "A06"]
    mode: Literal["AUTO", "MANUEL"]
    value: bool | float | None = None
    """`MANUEL` : marche / arrêt (booléen) ou consigne (nombre) ; `AUTO` : `null`."""
    requested_by: str = Field(min_length=1, max_length=100)
    ttl: int = Field(default=DEFAULT_TTL_S, gt=0, le=86_400)
    """Validité en secondes de temps simulé."""

    @model_validator(mode="after")
    def _value_matches_mode(self) -> CommandIn:
        if self.mode == "MANUEL" and self.value is None:
            raise ValueError("mode MANUEL : « value » est obligatoire")
        if self.mode == "AUTO" and self.value is not None:
            raise ValueError("mode AUTO : « value » doit être null")
        return self


AlertStatus = Literal["OUVERTE", "ACQUITTEE", "CLOSE"]


def create_app(
    settings: Settings | None = None,
    repository: Repository | None = None,
    publisher: Publisher | None = None,
) -> FastAPI:
    """Crée l'application.

    Sans `repository`, le démarrage ouvre la base, y charge les bassins, relit le dernier rapport
    de chacun, puis lance l'ingestion MQTT et la surveillance de présence. Les tests passent un
    `repository` factice : ni base ni broker, l'état temps réel (`app.state.live`) est piloté à
    la main, et les commandes partent vers `publisher`.
    """
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        park = load_park(settings.tanks_file)
        validator = ReportValidator.from_file(settings.report_schema_file)
        if repository is not None:
            app.state.repository = repository
            app.state.live = LivePark(park, repository, validator, publisher=publisher)
            await app.state.live.restore()
            yield
            return

        pool = await asyncpg.create_pool(settings.database_url, min_size=1, max_size=5)
        repo = PgRepository(pool, park.site)
        await repo.sync_tanks(park)
        log.info("%d bassins chargés depuis %s", len(park.tanks), settings.tanks_file)
        mqtt = MqttPublisher()
        live = LivePark(park, repo, validator, publisher=mqtt)
        await live.restore()
        app.state.repository = repo
        app.state.live = live
        tasks = [
            asyncio.create_task(run_ingest(settings, live, mqtt), name="ingest"),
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
            await live.alerts.writer.flush()
            await live.commands.writer.flush()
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

    # -- Alertes ---------------------------------------------------------------------------

    @app.get("/alerts")
    async def list_alerts(
        request: Request,
        status: Annotated[list[AlertStatus] | None, Query()] = None,
        tank: str | None = None,
        limit: Annotated[int, Query(gt=0, le=1000)] = 200,
    ) -> list[dict[str, Any]]:
        """Alertes, les plus récentes d'abord ; filtres par statut (répétable) et par bassin."""
        repo: Repository = request.app.state.repository
        return [a.to_json() for a in await repo.list_alerts(status, tank, limit)]

    @app.post("/alerts/{alert_id}/ack")
    async def acknowledge_alert(alert_id: UUID, body: AckIn, request: Request) -> dict[str, Any]:
        """Acquitte une alerte. Sans effet si elle l'est déjà ; close si sa cause a disparu."""
        live: LivePark = request.app.state.live
        try:
            alert = live.alerts.acknowledge(alert_id, body.by, live.sim_now())
        except AlertNotFoundError:
            raise HTTPException(404, "alerte inconnue ou déjà close") from None
        return alert.to_json()

    # -- Commandes ---------------------------------------------------------------------------

    @app.post("/tanks/{tank}/commands", status_code=202)
    async def send_command(tank: str, body: CommandIn, request: Request) -> dict[str, Any]:
        """Publie une commande vers le contrôleur du bassin. La réponse de l'edge arrive par le
        WebSocket (`type: command`) ou par `GET /commands/{id}`."""
        live: LivePark = request.app.state.live
        if tank not in live.tanks:
            raise HTTPException(404, f"bassin inconnu : {tank}")
        try:
            command = await live.commands.issue(
                tank, body.actuator, body.mode, body.value, body.requested_by, body.ttl
            )
        except PublishError as e:
            raise HTTPException(503, f"commande non publiée : {e}") from None
        return command.to_json()

    @app.get("/tanks/{tank}/commands")
    async def list_commands(
        tank: str, request: Request, limit: Annotated[int, Query(gt=0, le=1000)] = 50
    ) -> list[dict[str, Any]]:
        """Journal des commandes du bassin, les plus récentes d'abord."""
        live: LivePark = request.app.state.live
        if tank not in live.tanks:
            raise HTTPException(404, f"bassin inconnu : {tank}")
        repo: Repository = request.app.state.repository
        return [c.to_json() for c in await repo.list_commands(tank, limit)]

    @app.get("/commands/{command_id}")
    async def get_command(command_id: str, request: Request) -> dict[str, Any]:
        live: LivePark = request.app.state.live
        command = await live.commands.get(command_id)
        if command is None:
            raise HTTPException(404, "commande inconnue")
        return command.to_json()

    @app.websocket("/ws")
    async def realtime(websocket: WebSocket) -> None:
        """Temps réel : `snapshot` à la connexion, puis `report`, `presence`, `alert` et
        `command` (docs/contracts/fog-api.md)."""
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
