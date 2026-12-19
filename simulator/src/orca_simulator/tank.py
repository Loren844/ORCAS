"""Un bassin simulé : son modèle physique, ses capteurs, ses registres Modbus et ses incidents."""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from typing import Literal

from orca_model.tank import (
    DEFAULT_ACTUATORS,
    Actuators,
    TankParams,
    TankState,
    dose_ph,
    feed,
    step,
)

from .modbus_map import SENTINEL, Coil
from .sensors import SensorBank, true_reading
from .server import TankRegisters

SensorFaultType = Literal["drift", "stuck", "mute", "sentinel"]
ActuatorFaultType = Literal["broken", "unprimed"]

ACTUATOR_COILS: dict[str, Coil] = {
    "A01": Coil.A01_HEATER,
    "A02": Coil.A02_CHILLER,
    "A03": Coil.A03_AERATOR,
    "A04": Coil.A04_PUMP,
    "A05": Coil.A05_PH_INJECTOR,
    "A06": Coil.A06_LIGHT,
}
_ACTUATOR_FIELDS = {
    "A01": "heater",
    "A02": "chiller",
    "A03": "aerator",
    "A04": "pump",
    "A05": "ph_injector",
    "A06": "light",
}

PERTURBABLE: dict[str, tuple[float, float]] = {
    "temperature_c": (-5.0, 45.0),
    "room_c": (-10.0, 50.0),
    "o2_mg_l": (0.0, 20.0),
    "ph": (0.0, 14.0),
    "salinity_ppt": (0.0, 50.0),
    "nh3_mg_l": (0.0, 10.0),
    "reagent_pct": (0.0, 100.0),
}
"""Grandeurs de l'état physique modifiables par l'API d'incidents, et leurs bornes."""


@dataclass(frozen=True)
class SensorFault:
    type: SensorFaultType
    since_s: float
    """Début du défaut, temps simulé."""
    rate_per_h: float = 0.0
    """`drift` : biais ajouté par heure simulée, dans l'unité de la grandeur."""
    frozen_raw: int | None = None
    """`stuck` : valeur brute figée au début du défaut."""

    def to_json(self) -> dict[str, object]:
        out: dict[str, object] = {"type": self.type}
        if self.type == "drift":
            out["rate"] = self.rate_per_h
        return out


class SimulatedTank:
    """Relie le modèle physique d'un bassin à ses registres Modbus.

    À chaque pas : lecture des *coils*, avancée du modèle, mesure des capteurs et écriture des
    *input registers*. Le *coil* A05 est une impulsion : une écriture à 1 injecte une dose de
    correcteur pH, puis le simulateur le remet à 0. Le *coil* 6 déclenche une mesure de S08.

    Les incidents de l'API agissent ici : défauts de capteurs (appliqués aux registres, l'état
    physique reste vrai), pannes d'actionneurs (le *coil* reste tel que l'edge l'a écrit, mais
    l'organe ne fait rien), perturbations et nourrissage (appliqués à l'état physique).
    """

    def __init__(
        self,
        tank_id: str,
        params: TankParams,
        state: TankState,
        rng: random.Random,
        registers: TankRegisters | None = None,
        actuators: Actuators = DEFAULT_ACTUATORS,
        sim_now_s: float = 0.0,
        profile: str = "",
    ) -> None:
        self.id = tank_id
        self.profile = profile
        self.params = params
        self.state = state
        self.registers = registers or TankRegisters()
        self.sensors = SensorBank(rng)
        self.actuators = actuators
        """Actionneurs commandés (coils)."""
        self.sensor_faults: dict[str, SensorFault] = {}
        self.actuator_faults: dict[str, ActuatorFaultType] = {}
        self.sim_now_s = sim_now_s
        for coil, value in _coil_values(actuators).items():
            self.registers.set_coil(coil, value)
        self._publish(sim_now_s)

    def read_actuators(self) -> Actuators:
        get = self.registers.get_coil
        return Actuators(
            heater=get(Coil.A01_HEATER),
            chiller=get(Coil.A02_CHILLER),
            aerator=get(Coil.A03_AERATOR),
            pump=get(Coil.A04_PUMP),
            ph_injector=get(Coil.A05_PH_INJECTOR),
            light=get(Coil.A06_LIGHT),
        )

    def effective_actuators(self, commanded: Actuators) -> Actuators:
        """Ce que font vraiment les actionneurs : un organe en panne ne fait rien."""
        broken = {
            _ACTUATOR_FIELDS[a]: False for a, t in self.actuator_faults.items() if t == "broken"
        }
        return replace(commanded, **broken) if broken else commanded

    def tick(self, sim_now_s: float, dt_s: float) -> None:
        """Avance le bassin de `dt_s` secondes simulées, jusqu'à `sim_now_s`."""
        commanded = self.read_actuators()
        actuators = self.effective_actuators(commanded)
        if commanded.ph_injector:
            if actuators.ph_injector:
                self.state = dose_ph(self.params, self.state)
            self.registers.set_coil(Coil.A05_PH_INJECTOR, False)
        if self.registers.get_coil(Coil.S08_TRIGGER):
            self.sensors.trigger("S08")
            self.registers.set_coil(Coil.S08_TRIGGER, False)
        self.state = step(self.params, self.state, actuators, dt_s)
        self.actuators = commanded
        self._publish(sim_now_s, actuators)
        # L'impulsion ne compte qu'une fois dans la consommation.
        self.actuators = replace(commanded, ph_injector=False)

    # -- Incidents ---------------------------------------------------------------------------

    def perturb(self, quantity: str, *, set_to: float | None = None, offset: float = 0.0) -> float:
        """Fixe ou décale une grandeur de l'état physique ; renvoie la nouvelle valeur."""
        low, high = PERTURBABLE[quantity]
        value = set_to if set_to is not None else getattr(self.state, quantity) + offset
        value = min(high, max(low, value))
        self.state = replace(self.state, **{quantity: value})
        self._publish(self.sim_now_s)
        return value

    def feed(self, amount_mg_l: float | None = None) -> None:
        self.state = feed(self.params, self.state, amount_mg_l)

    def set_sensor_fault(
        self, sensor: str, fault_type: SensorFaultType, rate_per_h: float = 0.0
    ) -> SensorFault:
        spec = self.sensors.spec(sensor)
        self.clear_sensor_fault(sensor)
        fault = SensorFault(
            type=fault_type,
            since_s=self.sim_now_s,
            rate_per_h=rate_per_h,
            frozen_raw=self.registers.get_input(spec.register) if fault_type == "stuck" else None,
        )
        self.sensor_faults[sensor] = fault
        if fault_type == "mute":
            self.registers.mute(spec.register)
        self._publish(self.sim_now_s)
        return fault

    def clear_sensor_fault(self, sensor: str) -> bool:
        fault = self.sensor_faults.pop(sensor, None)
        if fault is None:
            return False
        self.registers.mute(self.sensors.spec(sensor).register, False)
        self._publish(self.sim_now_s)
        return True

    def set_actuator_fault(self, actuator: str, fault_type: ActuatorFaultType) -> None:
        if actuator not in ACTUATOR_COILS:
            raise KeyError(actuator)
        if fault_type == "unprimed":
            if actuator != "A04":
                raise ValueError("seule la pompe A04 peut être désamorcée")
            self.state = replace(self.state, pump_primed=False)
        self.actuator_faults[actuator] = fault_type
        self._publish(self.sim_now_s)

    def clear_actuator_fault(self, actuator: str) -> bool:
        fault = self.actuator_faults.pop(actuator, None)
        if fault is None:
            return False
        if fault == "unprimed":
            self.state = replace(self.state, pump_primed=True)
        self._publish(self.sim_now_s)
        return True

    # -- Capteurs ----------------------------------------------------------------------------

    def _publish(self, sim_now_s: float, actuators: Actuators | None = None) -> None:
        self.sim_now_s = sim_now_s
        effective = actuators or self.effective_actuators(self.actuators)
        reading = true_reading(self.params, self.state, effective)
        raws = self.sensors.update(reading, sim_now_s)
        for sensor, fault in self.sensor_faults.items():
            spec = self.sensors.spec(sensor)
            match fault.type:
                case "drift":
                    bias = fault.rate_per_h * (sim_now_s - fault.since_s) / 3600.0
                    raws[spec.register] = spec.encode(self.sensors.values[sensor] + bias)
                case "stuck" if fault.frozen_raw is not None:
                    raws[spec.register] = fault.frozen_raw
                case "sentinel":
                    raws[spec.register] = SENTINEL
        for register, raw in raws.items():
            self.registers.set_input(register, raw)

    def to_json(self) -> dict[str, object]:
        s = self.state
        commanded = self.actuators
        return {
            "id": self.id,
            "profile": self.profile,
            "state": {
                "temperature_c": round(s.temperature_c, 3),
                "room_c": round(s.room_c, 3),
                "o2_mg_l": round(s.o2_mg_l, 3),
                "ph": round(s.ph, 3),
                "salinity_ppt": round(s.salinity_ppt, 3),
                "nh3_mg_l": round(s.nh3_mg_l, 4),
                "reagent_pct": round(s.reagent_pct, 2),
                "food_mg_l": round(s.food_mg_l, 4),
                "pump_primed": s.pump_primed,
            },
            "actuators": {
                a: bool(getattr(commanded, field)) for a, field in _ACTUATOR_FIELDS.items()
            },
            "faults": {
                **{sensor: f.to_json() for sensor, f in self.sensor_faults.items()},
                **{a: {"type": t} for a, t in self.actuator_faults.items()},
            },
        }


def _coil_values(actuators: Actuators) -> dict[Coil, bool]:
    return {
        Coil.A01_HEATER: actuators.heater,
        Coil.A02_CHILLER: actuators.chiller,
        Coil.A03_AERATOR: actuators.aerator,
        Coil.A04_PUMP: actuators.pump,
        Coil.A05_PH_INJECTOR: actuators.ph_injector,
        Coil.A06_LIGHT: actuators.light,
    }
