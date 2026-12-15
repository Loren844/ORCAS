"""Décodage des messages MQTT reçus par le serveur de parc.

Fonctions pures, sans réseau : elles transforment un topic et une charge utile en objet du
domaine, ou lèvent `MessageError`.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

MEASUREMENT_FILTER = "orca/+/+/measurement/+"
"""Abonnement aux mesures brutes de tous les bassins (contrôleur v0)."""

REPORT_FILTER = "orca/+/+/report"
"""Rapports de bassin de tous les contrôleurs."""

PRESENCE_FILTER = "orca/+/+/presence"
"""Présence des contrôleurs : `{"online": true}`, *Last Will* `{"online": false}`."""

CLOCK_TOPIC = "orca/sim/clock"
"""Horloge simulée publiée par le simulateur (*retained*)."""

ALERT_FILTER = "orca/+/+/alert/+"
"""Alertes locales des contrôleurs (F2), criticité en dernier segment."""

COMMAND_ACK_FILTER = "orca/+/+/command/+/ack"
"""Réponses des contrôleurs aux commandes (F3)."""

SEVERITIES = ("critique", "majeure", "information")
"""Criticités, de la plus grave à la moins grave."""

ACTUATORS = ("A01", "A02", "A03", "A04", "A05", "A06")
"""Actionneurs pilotables (docs/contracts/modbus-map.md)."""

COMMAND_RESULTS = ("accepted", "clipped", "refused")


class MessageError(ValueError):
    """Message MQTT mal formé : il est journalisé puis ignoré."""


@dataclass(frozen=True)
class Measurement:
    """Mesure brute publiée sur `orca/{site}/{tank}/measurement/{quantity}`.

    `value` vaut `None` quand le capteur est en défaut (sentinelle Modbus).
    """

    site: str
    tank: str
    quantity: str
    sensor: str
    timestamp: datetime
    value: float | None
    unit: str


def parse_measurement(topic: str, payload: bytes | str) -> Measurement:
    site, tank, quantity = _measurement_topic(topic)

    try:
        data = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise MessageError(f"{topic} : JSON invalide ({e})") from e
    if not isinstance(data, dict):
        raise MessageError(f"{topic} : un objet JSON est attendu")

    return Measurement(
        site=site,
        tank=tank,
        quantity=quantity,
        sensor=_text(data, "sensor", topic),
        timestamp=_timestamp(data.get("timestamp"), topic),
        value=_value(data.get("value", ...), topic),
        unit=_text(data, "unit", topic),
    )


def _measurement_topic(topic: str) -> tuple[str, str, str]:
    parts = topic.split("/")
    if len(parts) != 5 or parts[0] != "orca" or parts[3] != "measurement" or "" in parts:
        raise MessageError(f"{topic} : orca/{{site}}/{{tank}}/measurement/{{quantity}} attendu")
    return parts[1], parts[2], parts[4]


def _text(data: dict, key: str, topic: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise MessageError(f"{topic} : champ « {key} » manquant ou vide")
    return value


def _value(value: object, topic: str) -> float | None:
    if value is ...:
        raise MessageError(f"{topic} : champ « value » manquant")
    if value is None:
        return None
    # `bool` est un sous-type d'`int` en Python : on l'exclut explicitement.
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise MessageError(f"{topic} : « value » doit être un nombre ou null")
    return float(value)


def _timestamp(value: object, topic: str) -> datetime:
    if not isinstance(value, str):
        raise MessageError(f"{topic} : champ « timestamp » manquant")
    try:
        ts = datetime.fromisoformat(value)
    except ValueError as e:
        raise MessageError(f"{topic} : horodatage ISO 8601 invalide ({value})") from e
    if ts.tzinfo is None:
        raise MessageError(f"{topic} : horodatage sans fuseau ({value}), UTC attendu")
    return ts


# ---------------------------------------------------------------------------------------------
# Rapport de bassin
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Report:
    """Rapport de bassin validé contre docs/contracts/rapport-de-bassin.schema.json.

    Les champs utiles au fog sont extraits ; `document` est le rapport reçu, tel quel.
    """

    site: str
    tank: str
    seq: int
    boot_id: UUID
    config_version: int
    window_start: datetime
    window_end: datetime
    """Horodatage de la mesure : fin de la fenêtre d'agrégation, temps simulé."""
    clock_synced: bool
    state_level: str
    degraded: bool
    mode: str | None
    document: dict[str, Any]

    @property
    def aggregates(self) -> dict[str, dict[str, Any]]:
        return self.document["aggregates"]


class ReportValidator:
    """Valide un rapport contre le JSON Schema du contrat, formats `date-time` et `uuid` compris."""

    def __init__(self, schema: dict[str, Any]) -> None:
        Draft202012Validator.check_schema(schema)
        self._validator = Draft202012Validator(
            schema, format_checker=Draft202012Validator.FORMAT_CHECKER
        )

    @classmethod
    def from_file(cls, path: Path) -> ReportValidator:
        with path.open(encoding="utf-8") as f:
            return cls(json.load(f))

    def error(self, document: object) -> str | None:
        """Première erreur de validation, lisible ; `None` si le document est valide."""
        error = best_match(self._validator.iter_errors(document))
        if error is None:
            return None
        where = "/".join(str(p) for p in error.absolute_path) or "racine"
        return f"{where} : {error.message}"


def parse_report(topic: str, payload: bytes | str, validator: ReportValidator) -> Report:
    site, tank = _tank_topic(topic, "report")
    data = _json_object(topic, payload)

    error = validator.error(data)
    if error is not None:
        raise MessageError(f"{topic} : rapport non conforme au schéma ({error})")

    identity = data["identity"]
    if (identity["site"], identity["tank"]) != (site, tank):
        raise MessageError(
            f"{topic} : identité {identity['site']}/{identity['tank']} différente du topic"
        )
    window = data["window"]
    start = _timestamp(window["start"], topic)
    end = _timestamp(window["end"], topic)
    if end <= start:
        raise MessageError(f"{topic} : fenêtre vide ou inversée ({start} → {end})")
    state = data["state"]
    return Report(
        site=site,
        tank=tank,
        seq=identity["seq"],
        boot_id=UUID(identity["boot_id"]),
        config_version=identity["config_version"],
        window_start=start,
        window_end=end,
        clock_synced=window["clock_synced"],
        state_level=state["level"],
        degraded=state["degraded"],
        mode=state.get("mode"),
        document=data,
    )


# ---------------------------------------------------------------------------------------------
# Présence et horloge simulée
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PresenceMessage:
    site: str
    tank: str
    online: bool


def parse_presence(topic: str, payload: bytes | str) -> PresenceMessage:
    site, tank = _tank_topic(topic, "presence")
    data = _json_object(topic, payload)
    online = data.get("online")
    if not isinstance(online, bool):
        raise MessageError(f"{topic} : champ « online » booléen attendu")
    return PresenceMessage(site=site, tank=tank, online=online)


@dataclass(frozen=True)
class SimClock:
    """Référence de l'horloge simulée : `sim = sim_epoch + (réel − real_epoch) × factor`.

    Époques en secondes Unix (UTC), comme publiées sur `orca/sim/clock`.
    """

    real_epoch: float
    sim_epoch: float
    factor: float

    def sim_now(self, real_now: float) -> datetime:
        return datetime.fromtimestamp(
            self.sim_epoch + (real_now - self.real_epoch) * self.factor, UTC
        )


def parse_clock(payload: bytes | str) -> SimClock:
    data = _json_object(CLOCK_TOPIC, payload)
    values = {}
    for key in ("real_epoch", "sim_epoch", "factor"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise MessageError(f"{CLOCK_TOPIC} : champ « {key} » numérique attendu")
        if not math.isfinite(value):
            raise MessageError(f"{CLOCK_TOPIC} : champ « {key} » non fini")
        values[key] = float(value)
    if values["factor"] <= 0:
        raise MessageError(f"{CLOCK_TOPIC} : facteur strictement positif attendu")
    return SimClock(**values)


# ---------------------------------------------------------------------------------------------
# Alertes (F2) et réponses aux commandes (F3)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EdgeAlert:
    """Alerte locale publiée sur `orca/{site}/{tank}/alert/{severity}`."""

    site: str
    tank: str
    severity: str
    type: str
    subject: str | None
    active: bool
    timestamp: datetime
    message: str | None
    detail: dict[str, Any] | None

    @property
    def cause(self) -> str:
        """Clé d'anti-répétition : `type` ou `type:subject`."""
        return self.type if self.subject is None else f"{self.type}:{self.subject}"


def parse_alert(topic: str, payload: bytes | str) -> EdgeAlert:
    parts = topic.split("/")
    if len(parts) != 5 or parts[0] != "orca" or parts[3] != "alert" or "" in parts:
        raise MessageError(f"{topic} : orca/{{site}}/{{tank}}/alert/{{severity}} attendu")
    severity = parts[4]
    if severity not in SEVERITIES:
        raise MessageError(f"{topic} : criticité « {severity} » inconnue")
    data = _json_object(topic, payload)
    subject = data.get("subject")
    if subject is not None and (not isinstance(subject, str) or not subject):
        raise MessageError(f"{topic} : « subject » doit être une chaîne non vide")
    active = data.get("active", True)
    if not isinstance(active, bool):
        raise MessageError(f"{topic} : « active » booléen attendu")
    message = data.get("message")
    if message is not None and not isinstance(message, str):
        raise MessageError(f"{topic} : « message » doit être une chaîne")
    detail = data.get("detail")
    if detail is not None and not isinstance(detail, dict):
        raise MessageError(f"{topic} : « detail » doit être un objet")
    return EdgeAlert(
        site=parts[1],
        tank=parts[2],
        severity=severity,
        type=_text(data, "type", topic),
        subject=subject,
        active=active,
        timestamp=_timestamp(data.get("timestamp"), topic),
        message=message or None,
        detail=detail,
    )


@dataclass(frozen=True)
class CommandAck:
    """Réponse du contrôleur sur `orca/{site}/{tank}/command/{actuator}/ack`."""

    site: str
    tank: str
    actuator: str
    id: str
    result: str
    reason: str | None
    value: bool | float | None


def parse_command_ack(topic: str, payload: bytes | str) -> CommandAck:
    parts = topic.split("/")
    if (
        len(parts) != 6
        or parts[0] != "orca"
        or parts[3] != "command"
        or parts[5] != "ack"
        or "" in parts
    ):
        raise MessageError(f"{topic} : orca/{{site}}/{{tank}}/command/{{actuator}}/ack attendu")
    data = _json_object(topic, payload)
    result = data.get("result")
    if result not in COMMAND_RESULTS:
        raise MessageError(f"{topic} : « result » doit valoir {', '.join(COMMAND_RESULTS)}")
    reason = data.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise MessageError(f"{topic} : « reason » doit être une chaîne")
    value = data.get("value")
    if value is not None and not isinstance(value, bool):
        value = _value(value, topic)
    return CommandAck(
        site=parts[1],
        tank=parts[2],
        actuator=parts[4],
        id=_text(data, "id", topic),
        result=result,
        reason=reason or None,
        value=value,
    )


# ---------------------------------------------------------------------------------------------
# Outils communs
# ---------------------------------------------------------------------------------------------


def _tank_topic(topic: str, kind: str) -> tuple[str, str]:
    parts = topic.split("/")
    if len(parts) != 4 or parts[0] != "orca" or parts[3] != kind or "" in parts:
        raise MessageError(f"{topic} : orca/{{site}}/{{tank}}/{kind} attendu")
    return parts[1], parts[2]


def _reject_constant(name: str) -> float:
    raise ValueError(f"{name} n'est pas un nombre JSON")


def _json_object(topic: str, payload: bytes | str) -> dict[str, Any]:
    try:
        # NaN et Infinity sont acceptés par Python mais pas par JSON : refusés.
        data = json.loads(payload, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as e:
        raise MessageError(f"{topic} : JSON invalide ({e})") from e
    if not isinstance(data, dict):
        raise MessageError(f"{topic} : un objet JSON est attendu")
    return data
