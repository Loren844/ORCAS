"""Ingestion MQTT : abonnement aux mesures et écriture en base."""

from __future__ import annotations

import asyncio
import logging

import aiomqtt

from orca_fog.messages import MEASUREMENT_FILTER, MessageError, parse_measurement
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


async def run_ingest(settings: Settings, repo: Repository) -> None:
    """Boucle infinie : se reconnecte au broker tant que la tâche n'est pas annulée."""
    while True:
        try:
            async with aiomqtt.Client(
                settings.mqtt_host, settings.mqtt_port, identifier="orca-fog"
            ) as client:
                await client.subscribe(MEASUREMENT_FILTER, qos=1)
                log.info(
                    "abonné à %s sur %s:%d",
                    MEASUREMENT_FILTER,
                    settings.mqtt_host,
                    settings.mqtt_port,
                )
                async for message in client.messages:
                    payload = message.payload
                    if not isinstance(payload, bytes | str):
                        payload = bytes(payload or b"")
                    await handle_message(repo, message.topic.value, payload)
        except aiomqtt.MqttError as e:
            log.warning(
                "broker injoignable (%s), nouvelle tentative dans %.0f s", e, RECONNECT_DELAY_S
            )
            await asyncio.sleep(RECONNECT_DELAY_S)
