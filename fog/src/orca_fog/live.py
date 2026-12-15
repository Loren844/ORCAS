"""État temps réel du parc : ingestion des rapports, présence des contrôleurs, diffusion WebSocket.

`LivePark` garde en mémoire, pour chaque bassin déclaré, le dernier rapport reçu et la présence de
son contrôleur, et pousse chaque changement aux clients du WebSocket `/ws`
(docs/contracts/fog-api.md). Il porte aussi le moteur d'alertes (`alerts`), alimenté par les
rapports, la présence et les alertes de l'edge, et le suivi des commandes (`commands`). Les
horodatages de réception sont en temps simulé, calculés avec l'horloge `orca/sim/clock`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from orca_fog.alerts import AlertEngine, Detection, presence_detection, report_detections
from orca_fog.commands import CommandService, Publisher
from orca_fog.messages import (
    MessageError,
    ReportValidator,
    SimClock,
    parse_alert,
    parse_clock,
    parse_command_ack,
    parse_presence,
    parse_report,
)
from orca_fog.repository import Repository
from orca_fog.sequence import SequenceTracker, Verdict
from orca_fog.tanks import Park

log = logging.getLogger(__name__)

REPORT_PERIOD = timedelta(minutes=5)
"""Période de publication du Rapport de bassin, en temps simulé."""

MISSED_PERIODS = 3
"""Un contrôleur sans rapport depuis 3 périodes passe HORS LIGNE (`timeout`)."""

CLIENT_QUEUE_SIZE = 1000
"""Messages en attente pour un client WebSocket ; au-delà, le client trop lent est déconnecté."""

PresenceReason = Literal["online", "last_will", "timeout"]


def iso(ts: datetime) -> str:
    """ISO 8601 UTC à la milliseconde, suffixe `Z`."""
    return ts.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Presence:
    online: bool
    since: datetime
    reason: PresenceReason

    def to_json(self) -> dict[str, Any]:
        return {"online": self.online, "since": iso(self.since), "reason": self.reason}


@dataclass
class TankLive:
    id: str
    label: str | None
    profile: str
    presence: Presence | None = None
    received_at: datetime | None = None
    window_start: datetime | None = None
    report: dict[str, Any] | None = None
    last_seen: datetime | None = None
    """Dernier signe de vie (rapport ou présence en ligne), temps simulé : départ du `timeout`."""

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "profile": self.profile,
            "presence": self.presence.to_json() if self.presence else None,
            "received_at": iso(self.received_at) if self.received_at else None,
            "report": self.report,
        }


@dataclass(eq=False)
class Client:
    """Un client du WebSocket : file des messages à lui envoyer."""

    queue: asyncio.Queue[dict[str, Any]] = field(
        default_factory=lambda: asyncio.Queue(CLIENT_QUEUE_SIZE)
    )
    overflow: asyncio.Event = field(default_factory=asyncio.Event)


class LivePark:
    def __init__(
        self,
        park: Park,
        repo: Repository,
        validator: ReportValidator,
        *,
        offline_after: timedelta = REPORT_PERIOD * MISSED_PERIODS,
        real_time: Callable[[], float] = time.time,
        publisher: Publisher | None = None,
    ) -> None:
        self.site = park.site
        ordered = sorted(park.tanks, key=lambda t: t.id)
        self.tanks = {t.id: TankLive(t.id, t.label, t.profile) for t in ordered}
        self.repo = repo
        self.validator = validator
        self.offline_after = offline_after
        self.clock: SimClock | None = None
        self.sequences = SequenceTracker()
        self._real_time = real_time
        self._clients: set[Client] = set()
        self._warned_no_clock = False
        self.alerts = AlertEngine(repo, self._broadcast)
        self.commands = CommandService(
            park.site, repo, publisher or _NoPublisher(), self._broadcast, self.sim_now
        )

    # -- Horloge -----------------------------------------------------------------------------

    def sim_now(self) -> datetime:
        """Maintenant, en temps simulé. Sans horloge reçue : temps réel (facteur 1), signalé."""
        if self.clock is None:
            if not self._warned_no_clock:
                log.warning("horloge simulée pas encore reçue sur orca/sim/clock : temps réel")
                self._warned_no_clock = True
            return datetime.fromtimestamp(self._real_time(), UTC)
        return self.clock.sim_now(self._real_time())

    def handle_clock(self, payload: bytes | str) -> None:
        try:
            self.clock = parse_clock(payload)
        except MessageError as e:
            log.warning("horloge ignorée : %s", e)
            return
        log.info(
            "horloge simulée : facteur %g, temps simulé %s", self.clock.factor, iso(self.sim_now())
        )

    # -- Démarrage ---------------------------------------------------------------------------

    async def restore(self) -> None:
        """Recharge de la base le dernier rapport de chaque bassin, l'état de séquence, les
        alertes non closes et les commandes en attente de réponse."""
        await self.alerts.restore()
        await self.commands.restore()
        for stored in await self.repo.latest_reports():
            self.sequences.restore(stored.tank, stored.seq, stored.boot_id, stored.boots)
            tank = self.tanks.get(stored.tank)
            if tank is not None:
                tank.report = stored.document
                tank.received_at = stored.received_at
                tank.window_start = stored.window_start

    # -- Rapports ----------------------------------------------------------------------------

    async def handle_report(self, topic: str, payload: bytes | str) -> bool:
        """Valide, contrôle la séquence, historise et diffuse un rapport.

        Renvoie `True` si le rapport est nouveau et écrit en base. Message invalide, doublon,
        rejeu suspect ou erreur de base : journalisé, jamais bloquant.
        """
        try:
            report = parse_report(topic, payload, self.validator)
        except MessageError as e:
            log.warning("rapport rejeté : %s", e)
            return False

        received_at = self.sim_now()
        name = f"{report.tank} seq {report.seq} ({iso(report.window_start)})"
        tank = self.tanks.get(report.tank)
        if tank is not None:
            self._seen(tank, received_at)

        check = self.sequences.check(report.tank, report.seq, report.boot_id)
        try:
            inserted = False
            if check.verdict is not Verdict.BEHIND:
                inserted = await self.repo.insert_report(report, received_at)
            stored = None
            if not inserted:
                # Même clé d'idempotence en base : doublon si c'est le même rapport.
                stored = await self.repo.stored_identity(report.tank, report.window_start)
        except Exception:
            log.exception("écriture impossible : %s", name)
            return False
        if not inserted:
            if stored == (report.seq, report.boot_id):
                log.info("doublon ignoré : %s", name)
            elif stored is not None:
                log.warning(
                    "rapport rejeté : %s, la fenêtre est déjà en base avec seq %d (boot_id %s)",
                    name,
                    stored[0],
                    stored[1],
                )
            else:
                log.warning(
                    "rejeu suspect rejeté : %s, seq déjà dépassé sans changement de boot_id",
                    name,
                )
            return False

        self.sequences.accept(report.tank, report.seq, report.boot_id, check)
        lag = received_at - report.window_end
        match check.verdict:
            case Verdict.GAP if check.missing:
                first, last = check.missing
                log.warning(
                    "trou de séquence : %s, seq %d à %d manquants (%d rapports)",
                    report.tank,
                    first,
                    last,
                    last - first + 1,
                )
            case Verdict.GAP_FILLED:
                log.info("trou comblé : %s, reçu avec %s de retard", name, lag)
            case Verdict.RESET:
                log.warning("seq réinitialisé : %s, nouveau boot_id %s", name, report.boot_id)
            case Verdict.PREVIOUS_BOOT:
                log.info("rapport d'un démarrage précédent : %s", name)
        log.debug("rapport accepté : %s, écart mesure / réception %s", name, lag)

        if tank is None:
            log.debug("bassin %s absent de tanks.yaml : historisé, non diffusé", report.tank)
            return True
        # Un rapport rejoué en retard est historisé, mais ne remplace pas un rapport plus récent.
        if tank.window_start is None or report.window_start > tank.window_start:
            tank.report = report.document
            tank.received_at = received_at
            tank.window_start = report.window_start
            self._broadcast(
                {
                    "type": "report",
                    "tank": tank.id,
                    "received_at": iso(received_at),
                    "report": report.document,
                }
            )
            for detection in report_detections(report):
                self.alerts.observe(detection)
        return True

    # -- Présence ----------------------------------------------------------------------------

    def handle_presence(self, topic: str, payload: bytes | str) -> None:
        try:
            message = parse_presence(topic, payload)
        except MessageError as e:
            log.warning("présence ignorée : %s", e)
            return
        tank = self.tanks.get(message.tank)
        if tank is None:
            log.debug("présence d'un bassin absent de tanks.yaml : %s", message.tank)
            return
        now = self.sim_now()
        if message.online:
            tank.last_seen = now
        self._set_presence(tank, message.online, "online" if message.online else "last_will", now)

    def _seen(self, tank: TankLive, now: datetime) -> None:
        """Rapport valide reçu (même doublon) : le contrôleur est vivant."""
        tank.last_seen = max(filter(None, (tank.last_seen, now)))
        presence = tank.presence
        if presence is None or (not presence.online and presence.reason == "timeout"):
            self._set_presence(tank, True, "online", now)

    def check_timeouts(self) -> None:
        """Passe HORS LIGNE (`timeout`) les contrôleurs en ligne sans rapport depuis 3 périodes."""
        watched = [
            t
            for t in self.tanks.values()
            if t.presence is not None and t.presence.online and t.last_seen is not None
        ]
        if not watched:
            return
        now = self.sim_now()
        for tank in watched:
            assert tank.last_seen is not None
            if now - tank.last_seen >= self.offline_after:
                log.warning(
                    "%s HORS LIGNE : aucun rapport depuis %s (temps simulé)",
                    tank.id,
                    now - tank.last_seen,
                )
                self._set_presence(tank, False, "timeout", now)

    async def watch_timeouts(self, interval_s: float = 1.0) -> None:
        """Boucle de `check_timeouts` et de l'expiration des commandes, en temps réel ; tourne
        jusqu'à annulation."""
        while True:
            self.check_timeouts()
            self.commands.check_expirations()
            await asyncio.sleep(interval_s)

    def _set_presence(
        self, tank: TankLive, online: bool, reason: PresenceReason, now: datetime
    ) -> None:
        current = tank.presence
        if current is not None and current.online == online and current.reason == reason:
            return
        tank.presence = Presence(online, now, reason)
        log.info("présence %s : %s (%s)", tank.id, "en ligne" if online else "HORS LIGNE", reason)
        self._broadcast({"type": "presence", "tank": tank.id, **tank.presence.to_json()})
        self.alerts.observe(presence_detection(tank.id, online, reason, now))

    # -- Alertes de l'edge et réponses aux commandes ----------------------------------------

    async def handle_alert(self, topic: str, payload: bytes | str) -> None:
        """Alerte locale de l'edge : journalisée (sans doublon), puis confiée au moteur."""
        try:
            alert = parse_alert(topic, payload)
        except MessageError as e:
            log.warning("alerte ignorée : %s", e)
            return
        try:
            new = await self.repo.insert_alert_event(alert, self.sim_now())
        except Exception:
            # Le moteur écarte de lui-même une détection déjà prise en compte.
            log.exception("journal des alertes indisponible : %s %s", alert.tank, alert.cause)
            new = True
        if not new:
            log.debug("alerte rejouée ignorée : %s %s %s", alert.tank, alert.cause, alert.timestamp)
            return
        if alert.tank not in self.tanks:
            log.debug("alerte d'un bassin absent de tanks.yaml : %s", alert.tank)
            return
        result = self.alerts.observe(
            Detection(
                tank=alert.tank,
                cause=alert.cause,
                active=alert.active,
                at=alert.timestamp,
                severity=alert.severity,
                message=alert.message or "",
                detail=alert.detail,
                source="edge",
            )
        )
        linked = result[0] if result else self.alerts.current(alert.tank, alert.cause)
        if linked is not None:
            alert_id = linked.id
            self.alerts.writer.submit(
                f"journal de l'alerte {alert.tank} {alert.cause}",
                lambda: self.repo.link_alert_event(alert, alert_id),
            )

    async def handle_command_ack(self, topic: str, payload: bytes | str) -> None:
        try:
            ack = parse_command_ack(topic, payload)
        except MessageError as e:
            log.warning("réponse de commande ignorée : %s", e)
            return
        try:
            await self.commands.handle_ack(ack)
        except Exception:
            log.exception("réponse de commande non traitée : %s", ack.id)

    # -- WebSocket ---------------------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "site": self.site,
            "tanks": [t.to_json() for t in self.tanks.values()],
            "alerts": [a.to_json() for a in self.alerts.open_alerts()],
        }

    def connect(self) -> Client:
        """Nouveau client : sa file commence par le `snapshot`, puis reçoit chaque changement."""
        client = Client()
        client.queue.put_nowait(self.snapshot())
        self._clients.add(client)
        return client

    def disconnect(self, client: Client) -> None:
        self._clients.discard(client)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def _broadcast(self, message: dict[str, Any]) -> None:
        for client in list(self._clients):
            try:
                client.queue.put_nowait(message)
            except asyncio.QueueFull:
                log.warning("client WebSocket trop lent : déconnecté")
                self._clients.discard(client)
                client.overflow.set()


class _NoPublisher:
    """Sans broker (tests de l'API) : toute commande échoue à la publication."""

    async def publish(self, topic: str, payload: bytes, qos: int) -> None:
        raise ConnectionError("aucun broker MQTT")
