"""Commandes d'actionneur (F3) : publication vers l'edge et suivi de sa réponse.

Le serveur de parc donne à chaque commande un identifiant de corrélation, la date d'émission
`issued_at` (temps simulé) et une durée de validité `ttl`, la publie en QoS 2 sur
`orca/{site}/{tank}/command/{actuator}`, puis attend la réponse du contrôleur sur `…/ack`
(docs/contracts/mqtt-topics.md). Chaque changement de statut est poussé aux clients du WebSocket.

Statuts : `pending` (publiée, sans réponse), `accepted`, `clipped`, `refused` (réponse de l'edge),
`expired` (pas de réponse avant `issued_at + ttl`), `failed` (publication impossible).
Une réponse arrivée après l'expiration est tout de même enregistrée : c'est l'edge qui fait foi.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from orca_fog.alerts import iso
from orca_fog.messages import CommandAck
from orca_fog.writer import OrderedWriter

if TYPE_CHECKING:
    from orca_fog.repository import Repository

log = logging.getLogger(__name__)

DEFAULT_TTL_S = 300
"""Validité par défaut d'une commande : 5 min simulées (5 s réelles au facteur 60)."""

RECENT_COMMANDS = 1000
"""Commandes gardées en mémoire : leur état y est plus frais qu'en base, écrite en différé."""

CommandStatus = Literal["pending", "accepted", "clipped", "refused", "expired", "failed"]
Mode = Literal["AUTO", "MANUEL"]
Value = bool | float | None


class Publisher(Protocol):
    async def publish(self, topic: str, payload: bytes, qos: int) -> None: ...


class PublishError(RuntimeError):
    """Le broker n'a pas accepté la commande."""


@dataclass
class Command:
    id: str
    site: str
    tank: str
    actuator: str
    mode: Mode
    value: Value
    requested_by: str
    issued_at: datetime
    ttl_s: int
    status: CommandStatus = "pending"
    reason: str | None = None
    applied_value: Value = None
    acked_at: datetime | None = None

    @property
    def expires_at(self) -> datetime:
        return self.issued_at + timedelta(seconds=self.ttl_s)

    @property
    def topic(self) -> str:
        return f"orca/{self.site}/{self.tank}/command/{self.actuator}"

    def message(self) -> dict[str, Any]:
        """Charge utile publiée vers l'edge."""
        return {
            "id": self.id,
            "mode": self.mode,
            "value": self.value,
            "requested_by": self.requested_by,
            "issued_at": iso(self.issued_at),
            "ttl": self.ttl_s,
        }

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "tank": self.tank,
            "actuator": self.actuator,
            "mode": self.mode,
            "value": self.value,
            "requested_by": self.requested_by,
            "issued_at": iso(self.issued_at),
            "ttl": self.ttl_s,
            "expires_at": iso(self.expires_at),
            "status": self.status,
            "reason": self.reason,
            "applied_value": self.applied_value,
            "acked_at": iso(self.acked_at),
        }


@dataclass
class CommandService:
    site: str
    repo: Repository
    publisher: Publisher
    broadcast: Callable[[dict[str, Any]], None]
    sim_now: Callable[[], datetime]
    writer: OrderedWriter = field(default_factory=OrderedWriter)
    _pending: dict[str, Command] = field(default_factory=dict, init=False)
    """Commandes publiées en attente de réponse, par identifiant."""
    _recent: OrderedDict[str, Command] = field(default_factory=OrderedDict, init=False)
    """Dernières commandes connues, en attente ou non."""

    async def restore(self) -> None:
        for command in await self.repo.pending_commands():
            self._pending[command.id] = command
            self._remember(command)

    async def issue(
        self,
        tank: str,
        actuator: str,
        mode: Mode,
        value: Value,
        requested_by: str,
        ttl_s: int = DEFAULT_TTL_S,
    ) -> Command:
        """Enregistre et publie une commande. Lève `PublishError` si le broker la refuse : la
        commande est alors enregistrée en `failed`."""
        command = Command(
            id=str(uuid.uuid4()),
            site=self.site,
            tank=tank,
            actuator=actuator,
            mode=mode,
            value=value,
            requested_by=requested_by,
            issued_at=self.sim_now(),
            ttl_s=ttl_s,
        )
        # En base avant publication : une réponse très rapide de l'edge trouve sa commande.
        await self.repo.insert_command(command)
        self._pending[command.id] = command
        self._remember(command)
        try:
            await self.publisher.publish(
                command.topic, json.dumps(command.message()).encode(), qos=2
            )
        except Exception as e:
            del self._pending[command.id]
            command.status = "failed"
            command.reason = f"publication impossible : {e}"
            log.error("commande %s non publiée : %s", command.id, e)
            self._changed(command)
            raise PublishError(str(e)) from e
        log.info(
            "commande %s publiée : %s %s %s=%s par %s",
            command.id,
            tank,
            actuator,
            mode,
            value,
            requested_by,
        )
        self._changed(command)
        return command

    async def get(self, command_id: str) -> Command | None:
        return self._recent.get(command_id) or await self.repo.get_command(command_id)

    async def handle_ack(self, ack: CommandAck) -> Command | None:
        """Réponse de l'edge : met la commande à jour. Doublon ou commande inconnue : ignoré."""
        command = await self.get(ack.id)
        if command is None:
            log.warning("réponse à une commande inconnue : %s", ack.id)
            return None
        if (ack.tank, ack.actuator) != (command.tank, command.actuator):
            log.warning(
                "réponse à %s reçue de %s/%s, commande adressée à %s/%s : ignorée",
                ack.id,
                ack.tank,
                ack.actuator,
                command.tank,
                command.actuator,
            )
            return None
        if command.acked_at is not None:
            log.debug("réponse en double ignorée : %s", ack.id)
            return None
        late = command.status == "expired"
        self._pending.pop(command.id, None)
        command.status = ack.result
        command.reason = ack.reason
        command.applied_value = ack.value
        command.acked_at = self.sim_now()
        log.info(
            "commande %s : %s%s%s",
            command.id,
            ack.result,
            f" ({ack.reason})" if ack.reason else "",
            " après expiration" if late else "",
        )
        self._changed(command)
        return command

    def check_expirations(self) -> None:
        """Passe en `expired` les commandes sans réponse après `issued_at + ttl`."""
        if not self._pending:
            return
        now = self.sim_now()
        for command in list(self._pending.values()):
            if now >= command.expires_at:
                del self._pending[command.id]
                command.status = "expired"
                command.reason = "aucune réponse du contrôleur avant expiration"
                log.warning("commande %s expirée sans réponse (%s)", command.id, command.tank)
                self._changed(command)

    def _remember(self, command: Command) -> None:
        self._recent[command.id] = command
        self._recent.move_to_end(command.id)
        while len(self._recent) > RECENT_COMMANDS:
            self._recent.popitem(last=False)

    def _changed(self, command: Command) -> None:
        snapshot = dataclasses.replace(command)
        self.writer.submit(f"commande {command.id}", lambda: self.repo.update_command(snapshot))
        self.broadcast({"type": "command", "command": command.to_json()})
