"""Horloge simulée, partagée par tous les composants.

Le simulateur publie sur `orca/sim/clock` (QoS 1, *retained*) :

    {"real_epoch": 1764590400.0, "sim_epoch": 1764590400.0, "factor": 600}

Époques en secondes Unix (UTC). Chaque composant calcule
`sim_now = sim_epoch + (real_now − real_epoch) × factor`. Un changement de facteur publie une
nouvelle référence, prise à l'instant du changement, pour que le temps simulé reste continu.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime

import paho.mqtt.client as mqtt

CLOCK_TOPIC = "orca/sim/clock"
MIN_FACTOR = 1.0
MAX_FACTOR = 600.0

log = logging.getLogger(__name__)


def check_factor(factor: float) -> float:
    if not MIN_FACTOR <= factor <= MAX_FACTOR:
        raise ValueError(f"facteur de l'horloge simulée hors de [{MIN_FACTOR:g}, {MAX_FACTOR:g}]")
    return factor


@dataclass(frozen=True)
class SimClock:
    real_epoch: float
    sim_epoch: float
    factor: float

    def __post_init__(self) -> None:
        check_factor(self.factor)

    @classmethod
    def start(cls, factor: float, sim_start: float | None = None, real_now: float | None = None):
        """Horloge qui démarre maintenant, au temps simulé `sim_start` (maintenant par défaut)."""
        now = time.time() if real_now is None else real_now
        return cls(real_epoch=now, sim_epoch=now if sim_start is None else sim_start, factor=factor)

    def sim_now(self, real_now: float | None = None) -> float:
        now = time.time() if real_now is None else real_now
        return self.sim_epoch + (now - self.real_epoch) * self.factor

    def with_factor(self, factor: float, real_now: float | None = None) -> SimClock:
        """Même temps simulé à l'instant du changement, nouveau facteur ensuite."""
        now = time.time() if real_now is None else real_now
        return replace(self, real_epoch=now, sim_epoch=self.sim_now(now), factor=factor)

    def payload(self) -> str:
        return json.dumps(
            {"real_epoch": self.real_epoch, "sim_epoch": self.sim_epoch, "factor": self.factor}
        )


def iso_utc(epoch_s: float) -> str:
    return datetime.fromtimestamp(epoch_s, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class ClockPublisher:
    """Publie l'horloge sur MQTT, et la republie à chaque (re)connexion au broker."""

    def __init__(self, host: str, port: int, clock: SimClock) -> None:
        self.clock = clock
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id="orca-simulator-clock"
        )
        self.client.on_connect = self._on_connect
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.client.connect_async(host, port)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code.is_failure:
            log.warning("connexion MQTT refusée : %s", reason_code)
            return
        log.info("connecté au broker MQTT, publication de l'horloge")
        self.publish()

    def publish(self, clock: SimClock | None = None) -> None:
        if clock is not None:
            self.clock = clock
        self.client.publish(CLOCK_TOPIC, self.clock.payload(), qos=1, retain=True)

    def close(self) -> None:
        self.client.loop_stop()
        self.client.disconnect()
