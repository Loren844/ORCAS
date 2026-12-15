"""Moteur d'alertes du serveur de parc : anti-répétition et cycle de vie (EX-A06).

Chaque détection est rattachée à une **cause** : un bassin et une clé (`presence`,
`quality:ph`, `threshold:temperature_c`…). Une cause n'a qu'une alerte tant que celle-ci n'est pas
close ; les détections suivantes la mettent à jour au lieu d'en créer une autre.

- **Confirmation** : l'alerte s'ouvre après `confirmations` détections actives consécutives. Les
  alertes de l'edge sont déjà confirmées par le contrôleur (3 mesures) : une seule suffit.
- **Ré-émission** : une alerte toujours active et non acquittée est ré-émise au plus toutes les
  15 min simulées ; une montée en criticité est émise tout de suite.
- **Cycle de vie** : `OUVERTE` → `ACQUITTEE` → `CLOSE`. L'alerte se ferme quand sa cause a disparu
  et qu'elle a été acquittée, dans n'importe quel ordre : une alerte résolue avant d'être vue reste
  affichée (`resolved_at`) jusqu'à son acquittement.

Les horodatages sont en temps simulé : celui de la détection (fenêtre du rapport, horodatage de
l'alerte de l'edge, changement de présence), pas celui de la réception. Une détection plus ancienne
que la dernière prise en compte (rejeu après coupure) ne change pas l'état de l'alerte.

Les événements émis (`opened`, `escalated`, `reemitted`) sont ceux qu'une notification doit
relayer (#27) ; les autres (`updated`, `acknowledged`, `resolved`, `closed`) tiennent l'interface
à jour.
"""

from __future__ import annotations

import dataclasses
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from orca_fog.messages import SEVERITIES, Report
from orca_fog.writer import OrderedWriter

if TYPE_CHECKING:
    from orca_fog.repository import Repository

log = logging.getLogger(__name__)

REEMIT_AFTER = timedelta(minutes=15)
"""Délai minimal entre deux émissions d'une même alerte toujours active (EX-A06)."""

REPORT_CONFIRMATIONS = 2
"""Rapports consécutifs nécessaires pour ouvrir une alerte de qualité : une fenêtre isolée
`INVALIDE` (un redémarrage de sonde) ne doit pas réveiller l'astreinte."""

Status = Literal["OUVERTE", "ACQUITTEE", "CLOSE"]
Source = Literal["edge", "fog"]
Event = Literal["opened", "escalated", "reemitted", "updated", "acknowledged", "resolved", "closed"]

EMISSIONS: frozenset[str] = frozenset({"opened", "escalated", "reemitted"})
"""Événements qui (re)portent l'alerte à l'attention de l'opérateur."""


def iso(ts: datetime | None) -> str | None:
    if ts is None:
        return None
    return ts.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def more_severe(a: str, b: str) -> bool:
    """`a` est strictement plus grave que `b`."""
    return SEVERITIES.index(a) < SEVERITIES.index(b)


@dataclass
class Alert:
    id: uuid.UUID
    tank: str
    cause: str
    source: Source
    severity: str
    status: Status
    message: str
    detail: dict[str, Any] | None
    opened_at: datetime
    last_seen_at: datetime
    last_emitted_at: datetime
    occurrences: int = 1
    resolved_at: datetime | None = None
    """Disparition de la cause ; `None` tant qu'elle est active."""
    acknowledged_at: datetime | None = None
    acknowledged_by: str | None = None
    closed_at: datetime | None = None

    @property
    def active(self) -> bool:
        return self.resolved_at is None

    def to_json(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "tank": self.tank,
            "cause": self.cause,
            "source": self.source,
            "severity": self.severity,
            "status": self.status,
            "active": self.active,
            "message": self.message,
            "detail": self.detail,
            "opened_at": iso(self.opened_at),
            "last_seen_at": iso(self.last_seen_at),
            "last_emitted_at": iso(self.last_emitted_at),
            "occurrences": self.occurrences,
            "resolved_at": iso(self.resolved_at),
            "acknowledged_at": iso(self.acknowledged_at),
            "acknowledged_by": self.acknowledged_by,
            "closed_at": iso(self.closed_at),
        }


@dataclass(frozen=True)
class Detection:
    """Une observation d'une cause : active (le problème est là) ou non (il a disparu)."""

    tank: str
    cause: str
    active: bool
    at: datetime
    severity: str = "majeure"
    message: str = ""
    detail: dict[str, Any] | None = None
    source: Source = "fog"
    confirmations: int = 1


@dataclass
class _Pending:
    """Détections actives consécutives d'une cause pas encore confirmée."""

    count: int
    last_at: datetime


class AlertNotFoundError(LookupError):
    pass


class AlertClosedError(RuntimeError):
    pass


@dataclass
class AlertEngine:
    repo: Repository
    broadcast: Callable[[dict[str, Any]], None]
    reemit_after: timedelta = REEMIT_AFTER
    writer: OrderedWriter = field(default_factory=OrderedWriter)
    _alerts: dict[tuple[str, str], Alert] = field(default_factory=dict, init=False)
    """Alertes non closes, par (bassin, cause)."""
    _pending: dict[tuple[str, str], _Pending] = field(default_factory=dict, init=False)

    async def restore(self) -> None:
        """Recharge de la base les alertes non closes."""
        for alert in await self.repo.open_alerts():
            self._alerts[(alert.tank, alert.cause)] = alert

    def open_alerts(self) -> list[Alert]:
        """Alertes non closes, les plus récentes d'abord."""
        return sorted(self._alerts.values(), key=lambda a: a.opened_at, reverse=True)

    def current(self, tank: str, cause: str) -> Alert | None:
        """Alerte non close de cette cause, s'il y en a une."""
        return self._alerts.get((tank, cause))

    def get(self, alert_id: uuid.UUID) -> Alert | None:
        return next((a for a in self._alerts.values() if a.id == alert_id), None)

    # -- Détections --------------------------------------------------------------------------

    def observe(self, d: Detection) -> tuple[Alert, Event] | None:
        """Prend en compte une détection ; renvoie l'alerte et l'événement produit, s'il y en a."""
        key = (d.tank, d.cause)
        alert = self._alerts.get(key)
        if alert is not None and d.at < alert.last_seen_at:
            log.debug("détection ancienne ignorée : %s %s %s", d.tank, d.cause, iso(d.at))
            return None
        if not d.active:
            self._pending.pop(key, None)
            return None if alert is None else self._resolve(alert, d.at)
        if alert is None:
            return self._confirm(d)
        return self._repeat(alert, d)

    def _confirm(self, d: Detection) -> tuple[Alert, Event] | None:
        key = (d.tank, d.cause)
        pending = self._pending.get(key)
        if pending is not None and d.at < pending.last_at:
            return None
        if pending is None or d.at > pending.last_at:
            pending = _Pending(count=1 if pending is None else pending.count + 1, last_at=d.at)
            self._pending[key] = pending
        if pending.count < d.confirmations:
            log.debug("%s %s : détection %d/%d", d.tank, d.cause, pending.count, d.confirmations)
            return None
        del self._pending[key]
        alert = Alert(
            id=uuid.uuid4(),
            tank=d.tank,
            cause=d.cause,
            source=d.source,
            severity=d.severity,
            status="OUVERTE",
            message=d.message or d.cause,
            detail=d.detail,
            opened_at=d.at,
            last_seen_at=d.at,
            last_emitted_at=d.at,
        )
        self._alerts[key] = alert
        log.warning("alerte %s ouverte : %s %s (%s)", d.severity, d.tank, d.cause, alert.message)
        return self._emit(alert, "opened")

    def _repeat(self, alert: Alert, d: Detection) -> tuple[Alert, Event] | None:
        """Nouvelle détection active d'une cause qui a déjà son alerte : pas de nouvelle alerte."""
        if d.at == alert.last_seen_at and alert.active:
            return None  # même détection reçue deux fois
        alert.occurrences += 1
        alert.last_seen_at = d.at
        if d.message:
            alert.message = d.message
        if d.detail is not None:
            alert.detail = d.detail
        reactivated = not alert.active
        alert.resolved_at = None

        event: Event | None = None
        if more_severe(d.severity, alert.severity):
            alert.severity = d.severity
            if alert.status == "ACQUITTEE":
                # Plus grave que ce que l'opérateur a acquitté : à revoir.
                alert.status = "OUVERTE"
                alert.acknowledged_at = None
                alert.acknowledged_by = None
            alert.last_emitted_at = d.at
            event = "escalated"
            log.warning("alerte aggravée en %s : %s %s", d.severity, alert.tank, alert.cause)
        else:
            if d.severity != alert.severity:
                alert.severity = d.severity
                event = "updated"
            if alert.status == "OUVERTE" and d.at - alert.last_emitted_at >= self.reemit_after:
                alert.last_emitted_at = d.at
                event = "reemitted"
                log.info("alerte ré-émise : %s %s", alert.tank, alert.cause)
            elif reactivated:
                event = "updated"
        if event is None:
            self._save(alert)
            return None
        return self._emit(alert, event)

    def _resolve(self, alert: Alert, at: datetime) -> tuple[Alert, Event] | None:
        if not alert.active:
            return None
        alert.resolved_at = at
        alert.last_seen_at = at
        if alert.status == "ACQUITTEE":
            return self._close(alert, at)
        log.info("cause disparue, alerte non acquittée : %s %s", alert.tank, alert.cause)
        return self._emit(alert, "resolved")

    def _close(self, alert: Alert, at: datetime) -> tuple[Alert, Event]:
        alert.status = "CLOSE"
        alert.closed_at = at
        del self._alerts[(alert.tank, alert.cause)]
        log.info("alerte close : %s %s", alert.tank, alert.cause)
        return self._emit(alert, "closed")

    # -- Acquittement ------------------------------------------------------------------------

    def acknowledge(self, alert_id: uuid.UUID, by: str, at: datetime) -> Alert:
        """Acquitte une alerte ; sans effet si elle l'est déjà. Close si sa cause a disparu.

        Lève `AlertNotFoundError` si l'alerte n'est pas parmi les alertes non closes.
        """
        alert = self.get(alert_id)
        if alert is None:
            raise AlertNotFoundError(str(alert_id))
        if alert.status == "ACQUITTEE":
            return alert
        alert.status = "ACQUITTEE"
        alert.acknowledged_at = at
        alert.acknowledged_by = by
        log.info("alerte acquittée par %s : %s %s", by, alert.tank, alert.cause)
        if not alert.active:
            self._close(alert, at)
        else:
            self._emit(alert, "acknowledged")
        return alert

    # -- Diffusion et persistance -----------------------------------------------------------

    def _emit(self, alert: Alert, event: Event) -> tuple[Alert, Event]:
        self._save(alert)
        self.broadcast({"type": "alert", "event": event, "alert": alert.to_json()})
        return alert, event

    def _save(self, alert: Alert) -> None:
        snapshot = dataclasses.replace(alert)
        self.writer.submit(
            f"alerte {alert.tank} {alert.cause}", lambda: self.repo.save_alert(snapshot)
        )


# ---------------------------------------------------------------------------------------------
# Détections tirées des messages reçus par le fog
# ---------------------------------------------------------------------------------------------

QUALITY_SEVERITY = {"INVALIDE": "majeure", "SUSPECTE": "information"}
"""Perte de couverture d'une grandeur (EX-A08) : `INVALIDE` ne surveille plus rien."""


def report_detections(report: Report) -> list[Detection]:
    """Qualité de chaque grandeur du rapport : une cause `quality:{grandeur}`.

    Les franchissements de seuil sont confirmés et publiés par l'edge sur `alert/{severity}`
    (#12) : le fog ne les recalcule pas, pour qu'une cause ne donne qu'une alerte.
    """
    detections = []
    for quantity, agg in sorted(report.aggregates.items()):
        quality = agg["quality"]
        severity = QUALITY_SEVERITY.get(quality)
        reason = agg.get("reason")
        message = f"{quantity} {quality}" + (f" : {reason}" if reason else "")
        detections.append(
            Detection(
                tank=report.tank,
                cause=f"quality:{quantity}",
                active=severity is not None,
                at=report.window_end,
                severity=severity or "information",
                message=message,
                detail={"quality": quality, "reason": reason},
                confirmations=REPORT_CONFIRMATIONS,
            )
        )
    return detections


def presence_detection(tank: str, online: bool, reason: str, at: datetime) -> Detection:
    """Contrôleur hors ligne (*Last Will* ou 3 périodes sans rapport) : cause `presence`."""
    why = "perte de connexion (Last Will)" if reason == "last_will" else "aucun rapport reçu"
    return Detection(
        tank=tank,
        cause="presence",
        active=not online,
        at=at,
        severity="majeure",
        message=f"Contrôleur HORS LIGNE : {why}",
        detail={"reason": reason},
    )
