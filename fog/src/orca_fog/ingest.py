"""Ingestion MQTT : mesures, rapports, présence et horloge simulée."""

from __future__ import annotations

import asyncio
import logging

import aiomqtt

from orca_fog.live import LivePark
from orca_fog.messages import (
    CLOCK_TOPIC,
    MEASUREMENT_FILTER,
    PRESENCE_FILTER,
    REPORT_FILTER,
    MessageError,
    parse_measurement,
)
from orca_fog.repository import Repository
from orca_fog.settings import Settings

log = logging.getLogger(__name__)

RECONNECT_DELAY_S = 3.0


async def handle_message(repo: Repository, topic: str, payload: bytes | str) -> None:
    """Traite un message. Message invalide ou erreur de base : journalisé, jamais bloquant."""
    try:
        measurement = parse_measurement(topic, payload)
    except MessageError as e:
        log.warning("message ignoré : %s", e)
        return
    try:
        inserted = await repo.insert_measurement(measurement)
    except Exception:
        log.exception("écriture impossible : %s", topic)
        return
    if not inserted:
        log.debug("doublon ignoré : %s %s", topic, measurement.timestamp)


# L'horloge d'abord : les messages *retained* arrivent dans l'ordre des abonnements, et la
# réception des rapports et des présences est datée avec elle.
SUBSCRIPTIONS = (CLOCK_TOPIC, PRESENCE_FILTER, REPORT_FILTER, MEASUREMENT_FILTER)


async def dispatch(live: LivePark, topic: aiomqtt.Topic, payload: bytes | str) -> None:
    """Aiguille un message selon son topic."""
    if topic.matches(REPORT_FILTER):
        await live.handle_report(topic.value, payload)
    elif topic.matches(PRESENCE_FILTER):
        live.handle_presence(topic.value, payload)
    elif topic.matches(CLOCK_TOPIC):
        live.handle_clock(payload)
    elif topic.matches(MEASUREMENT_FILTER):
        await handle_message(live.repo, topic.value, payload)


async def run_ingest(settings: Settings, live: LivePark) -> None:
    """Boucle infinie : se reconnecte au broker tant que la tâche n'est pas annulée."""
    while True:
        try:
            async with aiomqtt.Client(
                settings.mqtt_host, settings.mqtt_port, identifier="orca-fog"
            ) as client:
                for topic in SUBSCRIPTIONS:
                    await client.subscribe(topic, qos=1)
                log.info(
                    "abonné à %s sur %s:%d",
                    ", ".join(SUBSCRIPTIONS),
                    settings.mqtt_host,
                    settings.mqtt_port,
                )
                async for message in client.messages:
                    payload = message.payload
                    if not isinstance(payload, bytes | str):
                        payload = bytes(payload or b"")
                    await dispatch(live, message.topic, payload)
        except aiomqtt.MqttError as e:
            log.warning(
                "broker injoignable (%s), nouvelle tentative dans %.0f s", e, RECONNECT_DELAY_S
            )
            await asyncio.sleep(RECONNECT_DELAY_S)
