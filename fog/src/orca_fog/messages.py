"""Décodage des messages MQTT reçus par le serveur de parc.

Fonctions pures, sans réseau : elles transforment un topic et une charge utile en objet du
domaine, ou lèvent `MessageError`.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime

MEASUREMENT_FILTER = "orca/+/+/measurement/+"
"""Abonnement aux mesures brutes de tous les bassins (contrôleur v0)."""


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
