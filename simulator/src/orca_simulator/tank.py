"""Un bassin simulé : son modèle physique, ses capteurs et ses registres Modbus."""

from __future__ import annotations

import random
from dataclasses import replace

from orca_model.tank import (
    DEFAULT_ACTUATORS,
    Actuators,
    TankParams,
    TankState,
    dose_ph,
    step,
)

from .modbus_map import Coil
from .sensors import SensorBank, true_reading
from .server import TankRegisters


class SimulatedTank:
    """Relie le modèle physique d'un bassin à ses registres Modbus.

    À chaque pas : lecture des *coils*, avancée du modèle, mesure des capteurs et écriture des
    *input registers*. Le *coil* A05 est une impulsion : une écriture à 1 injecte une dose de
    correcteur pH, puis le simulateur le remet à 0.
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
    ) -> None:
        self.id = tank_id
        self.params = params
        self.state = state
        self.registers = registers or TankRegisters()
        self.sensors = SensorBank(rng)
        self.actuators = actuators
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

    def tick(self, sim_now_s: float, dt_s: float) -> None:
        """Avance le bassin de `dt_s` secondes simulées, jusqu'à `sim_now_s`."""
        actuators = self.read_actuators()
        if actuators.ph_injector:
            self.state = dose_ph(self.params, self.state)
            self.registers.set_coil(Coil.A05_PH_INJECTOR, False)
        self.state = step(self.params, self.state, actuators, dt_s)
        self.actuators = actuators
        self._publish(sim_now_s)
        # L'impulsion ne compte qu'une fois dans la consommation.
        self.actuators = replace(actuators, ph_injector=False)

    def _publish(self, sim_now_s: float) -> None:
        reading = true_reading(self.params, self.state, self.actuators)
        for register, raw in self.sensors.update(reading, sim_now_s).items():
            self.registers.set_input(register, raw)


def _coil_values(actuators: Actuators) -> dict[Coil, bool]:
    return {
        Coil.A01_HEATER: actuators.heater,
        Coil.A02_CHILLER: actuators.chiller,
        Coil.A03_AERATOR: actuators.aerator,
        Coil.A04_PUMP: actuators.pump,
        Coil.A05_PH_INJECTOR: actuators.ph_injector,
        Coil.A06_LIGHT: actuators.light,
    }
