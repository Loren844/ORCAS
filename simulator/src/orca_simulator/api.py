"""API d'incidents (docs/contracts/chaos-api.md) : provoquer chaque incident de la démo par une
requête HTTP, et le retirer.

Chaque injection et chaque retrait est noté dans un journal horodaté en temps réel et en temps
simulé (`GET /injections`), pour mesurer les délais de détection K01 et K02.
"""

from __future__ import annotations

import itertools
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, model_validator

from .clock import MAX_FACTOR, MIN_FACTOR, ClockFault, ClockPublisher, iso_utc
from .network import NetworkControl, NetworkError
from .simulation import Simulation
from .tank import ACTUATOR_COILS, SimulatedTank

log = logging.getLogger(__name__)

SENSORS = ("S01", "S02", "S03", "S04", "S05", "S06", "S08", "S13", "S18", "S19")
CLOCK_DEVICE = "clock"


@dataclass
class Injection:
    id: int
    real_time: float
    sim_time: float
    tank: str | None
    action: str
    detail: dict[str, Any]

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "real_time": _iso_ms(self.real_time),
            "sim_time": _iso_ms(self.sim_time),
            "tank": self.tank,
            "action": self.action,
            "detail": self.detail,
        }


def _iso_ms(epoch_s: float) -> str:
    return (
        datetime.fromtimestamp(epoch_s, UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


@dataclass
class ChaosController:
    """État des incidents en cours, appliqués à la simulation."""

    simulation: Simulation
    network: NetworkControl
    publisher: ClockPublisher | None = None
    journal: list[Injection] = field(default_factory=list)
    disconnected: set[str] = field(default_factory=set)
    clock_faults: dict[str, ClockFault] = field(default_factory=dict)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def tank(self, tank_id: str) -> SimulatedTank:
        for tank in self.simulation.tanks:
            if tank.id == tank_id:
                return tank
        raise HTTPException(404, f"bassin inconnu : {tank_id}")

    def record(self, tank: str | None, action: str, **detail: Any) -> Injection:
        now = time.time()
        entry = Injection(
            id=next(self._ids),
            real_time=now,
            sim_time=self.simulation.clock.sim_now(now),
            tank=tank,
            action=action,
            detail=detail,
        )
        self.journal.append(entry)
        log.warning("incident %s %s %s", action, tank or "parc", detail)
        return entry

    def tank_json(self, tank: SimulatedTank) -> dict[str, Any]:
        out = tank.to_json()
        if tank.id in self.clock_faults:
            out["faults"][CLOCK_DEVICE] = self.clock_faults[tank.id].to_json()
        out["network_connected"] = tank.id not in self.disconnected
        return out

    def republish_clock(self) -> None:
        if self.publisher is not None:
            self.publisher.faults = self.clock_faults
            self.publisher.publish(self.simulation.clock)


# ---------------------------------------------------------------------------------------------
# Corps des requêtes
# ---------------------------------------------------------------------------------------------


class PerturbIn(BaseModel):
    quantity: Literal[
        "temperature_c", "room_c", "o2_mg_l", "ph", "salinity_ppt", "nh3_mg_l", "reagent_pct"
    ]
    set: float | None = None
    """Nouvelle valeur."""
    offset: float | None = None
    """Décalage ajouté à la valeur actuelle."""

    @model_validator(mode="after")
    def _one_of(self) -> PerturbIn:
        if (self.set is None) == (self.offset is None):
            raise ValueError("préciser « set » ou « offset », pas les deux")
        return self


class FaultIn(BaseModel):
    device: str = Field(description="S01…S19, A01…A06 ou « clock »")
    type: Literal["drift", "stuck", "mute", "sentinel", "broken", "unprimed", "offset", "silent"]
    rate: float = 0.0
    """`drift` : biais ajouté par heure simulée, dans l'unité de la grandeur."""
    offset_s: float = 0.0
    """`offset` (horloge) : décalage de l'horloge du bassin, en secondes simulées."""


class NetworkIn(BaseModel):
    connected: bool


class FeedingIn(BaseModel):
    amount_mg_l: Annotated[float, Field(ge=0, le=1)] | None = None
    """Ammoniaque libérée par le repas ; un repas standard par défaut."""


class ClockIn(BaseModel):
    factor: float = Field(ge=MIN_FACTOR, le=MAX_FACTOR)


SENSOR_FAULTS = {"drift", "stuck", "mute", "sentinel"}
ACTUATOR_FAULTS = {"broken", "unprimed"}
CLOCK_FAULTS = {"offset", "silent"}


# ---------------------------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------------------------


def create_api(chaos: ChaosController) -> FastAPI:
    app = FastAPI(
        title="ORCA : API d'incidents du simulateur",
        version="1.0.0",
        description="Provoque et retire les incidents de la démo (docs/contracts/chaos-api.md).",
    )
    app.state.chaos = chaos

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/tanks")
    def list_tanks() -> list[dict[str, Any]]:
        """État physique vrai de chaque bassin, actionneurs commandés et incidents en cours."""
        return [chaos.tank_json(t) for t in chaos.simulation.tanks]

    @app.get("/tanks/{tank_id}")
    def get_tank(tank_id: str) -> dict[str, Any]:
        return chaos.tank_json(chaos.tank(tank_id))

    @app.post("/tanks/{tank_id}/perturb")
    def perturb(tank_id: str, body: PerturbIn) -> dict[str, Any]:
        """Fixe (`set`) ou décale (`offset`) une grandeur physique du bassin."""
        tank = chaos.tank(tank_id)
        before = getattr(tank.state, body.quantity)
        value = tank.perturb(
            body.quantity, set_to=body.set, offset=body.offset if body.offset is not None else 0
        )
        chaos.record(
            tank.id,
            "perturb",
            quantity=body.quantity,
            before=round(before, 4),
            after=round(value, 4),
        )
        return chaos.tank_json(tank)

    @app.post("/tanks/{tank_id}/faults")
    def set_fault(tank_id: str, body: FaultIn) -> dict[str, Any]:
        """Défaut de capteur (`drift`, `stuck`, `mute`, `sentinel`), d'actionneur (`broken`,
        `unprimed` pour la pompe A04) ou d'horloge (`offset`, `silent`)."""
        tank = chaos.tank(tank_id)
        device = body.device
        if device in SENSORS:
            if body.type not in SENSOR_FAULTS:
                raise HTTPException(422, f"défaut de capteur attendu : {sorted(SENSOR_FAULTS)}")
            tank.set_sensor_fault(device, body.type, body.rate)  # type: ignore[arg-type]
        elif device in ACTUATOR_COILS:
            if body.type not in ACTUATOR_FAULTS:
                raise HTTPException(422, f"panne d'actionneur attendue : {sorted(ACTUATOR_FAULTS)}")
            try:
                tank.set_actuator_fault(device, body.type)  # type: ignore[arg-type]
            except ValueError as e:
                raise HTTPException(422, str(e)) from None
        elif device == CLOCK_DEVICE:
            if body.type not in CLOCK_FAULTS:
                raise HTTPException(422, f"défaut d'horloge attendu : {sorted(CLOCK_FAULTS)}")
            chaos.clock_faults[tank.id] = ClockFault(body.type, body.offset_s)  # type: ignore[arg-type]
            chaos.republish_clock()
        else:
            raise HTTPException(404, f"équipement inconnu : {device}")
        detail: dict[str, Any] = {"device": device, "type": body.type}
        if body.type == "drift":
            detail["rate"] = body.rate
        if body.type == "offset":
            detail["offset_s"] = body.offset_s
        chaos.record(tank.id, "fault", **detail)
        return chaos.tank_json(tank)

    @app.delete("/tanks/{tank_id}/faults/{device}")
    def clear_fault(tank_id: str, device: str) -> dict[str, Any]:
        tank = chaos.tank(tank_id)
        if device in SENSORS:
            cleared = tank.clear_sensor_fault(device)
        elif device in ACTUATOR_COILS:
            cleared = tank.clear_actuator_fault(device)
        elif device == CLOCK_DEVICE:
            cleared = chaos.clock_faults.pop(tank.id, None) is not None
            if cleared:
                chaos.republish_clock()
        else:
            raise HTTPException(404, f"équipement inconnu : {device}")
        if not cleared:
            raise HTTPException(404, f"aucun défaut en cours sur {device}")
        chaos.record(tank.id, "fault_cleared", device=device)
        return chaos.tank_json(tank)

    @app.post("/tanks/{tank_id}/network")
    def set_network(tank_id: str, body: NetworkIn) -> dict[str, Any]:
        """Coupe (`false`) ou rétablit (`true`) la liaison réseau du contrôleur du bassin."""
        tank = chaos.tank(tank_id)
        connected = tank.id not in chaos.disconnected
        if connected != body.connected:
            try:
                chaos.network.set_connected(tank.id, body.connected)
            except NetworkError as e:
                raise HTTPException(503, str(e)) from None
            if body.connected:
                chaos.disconnected.discard(tank.id)
            else:
                chaos.disconnected.add(tank.id)
            chaos.record(tank.id, "network", connected=body.connected)
        return chaos.tank_json(tank)

    @app.post("/tanks/{tank_id}/feeding")
    def feeding(tank_id: str, body: FeedingIn | None = None) -> dict[str, Any]:
        """Nourrissage déclaré : la nourriture se décompose en ammoniaque, pic 2 à 3 h après."""
        tank = chaos.tank(tank_id)
        amount = body.amount_mg_l if body is not None else None
        tank.feed(amount)
        chaos.record(
            tank.id,
            "feeding",
            amount_mg_l=amount if amount is not None else tank.params.feed_nh3_mg_l,
        )
        return chaos.tank_json(tank)

    @app.get("/clock")
    def get_clock() -> dict[str, Any]:
        clock = chaos.simulation.clock
        return {
            "factor": clock.factor,
            "sim_now": iso_utc(clock.sim_now()),
            "real_epoch": clock.real_epoch,
            "sim_epoch": clock.sim_epoch,
        }

    @app.put("/clock")
    def set_clock(body: ClockIn) -> dict[str, Any]:
        """Change le facteur d'accélération ; le temps simulé reste continu."""
        before = chaos.simulation.clock.factor
        chaos.simulation.tick()
        chaos.simulation.clock = chaos.simulation.clock.with_factor(body.factor)
        chaos.republish_clock()
        chaos.record(None, "clock_factor", before=before, after=body.factor)
        return get_clock()

    @app.get("/injections")
    def injections() -> list[dict[str, Any]]:
        """Journal des injections et des retraits, du plus ancien au plus récent."""
        return [i.to_json() for i in chaos.journal]

    return app
