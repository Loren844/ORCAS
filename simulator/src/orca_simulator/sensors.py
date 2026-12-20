"""Capteurs simulés : mesure bruitée de l'état du modèle, à la précision et à la période de
chaque sonde (rapport data, §2.2 ; carte Modbus).

Le bruit est gaussien, d'écart-type égal à la moitié de la précision annoncée par le
constructeur. Chaque capteur rafraîchit sa valeur à sa période propre et la conserve entre deux
mesures, comme un analyseur réel : l'ammoniaque, mesurée par colorimétrie, ne change que
toutes les 6 h.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass

from orca_model.tank import Actuators, TankParams, TankState, flow_l_min, power_w

from .modbus_map import (
    InputRegister,
    celsius_to_fahrenheit,
    clamp_raw,
)


@dataclass(frozen=True)
class Reading:
    """Valeurs physiques vraies, avant mesure."""

    temperature_c: float
    ph: float
    o2_mg_l: float
    salinity_ppt: float
    nh3_mg_l: float
    flow_l_min: float
    power_w: float
    reagent_pct: float


def true_reading(params: TankParams, state: TankState, actuators: Actuators) -> Reading:
    return Reading(
        temperature_c=state.temperature_c,
        ph=state.ph,
        o2_mg_l=state.o2_mg_l,
        salinity_ppt=state.salinity_ppt,
        nh3_mg_l=state.nh3_mg_l,
        flow_l_min=flow_l_min(params, state, actuators),
        power_w=power_w(params, actuators),
        reagent_pct=state.reagent_pct,
    )


@dataclass(frozen=True)
class SensorSpec:
    """Un capteur : ce qu'il mesure, sa précision, sa plage, son échelle Modbus."""

    id: str
    register: InputRegister
    measure: Callable[[Reading], float]
    noise_abs: float
    """Écart-type absolu du bruit, dans l'unité de la grandeur."""
    noise_rel: float
    """Écart-type relatif du bruit, en fraction de la valeur."""
    low: float
    high: float
    """Plage de mesure du capteur."""
    period_s: float
    encode: Callable[[float], int]

    def sample(self, reading: Reading, rng: random.Random) -> float:
        value = self.measure(reading)
        sigma = self.noise_abs + self.noise_rel * abs(value)
        noisy = value + rng.gauss(0.0, sigma) if sigma > 0 else value
        return min(self.high, max(self.low, noisy))


def _scaled(factor: float) -> Callable[[float], int]:
    return lambda value: clamp_raw(value * factor)


SENSORS: tuple[SensorSpec, ...] = (
    SensorSpec(
        "S01",
        InputRegister.S01_TEMPERATURE_1,
        lambda r: r.temperature_c,
        noise_abs=0.1,
        noise_rel=0.0,
        low=-10.0,
        high=60.0,
        period_s=60.0,
        encode=_scaled(100),
    ),
    SensorSpec(
        "S02",
        InputRegister.S02_TEMPERATURE_2,
        lambda r: r.temperature_c,
        noise_abs=0.1,
        noise_rel=0.0,
        low=-10.0,
        high=60.0,
        period_s=60.0,
        encode=lambda t: clamp_raw(celsius_to_fahrenheit(t) * 10),
    ),
    SensorSpec(
        "S03",
        InputRegister.S03_PH,
        lambda r: r.ph,
        noise_abs=0.05,
        noise_rel=0.0,
        low=0.0,
        high=14.0,
        period_s=60.0,
        encode=_scaled(100),
    ),
    SensorSpec(
        "S04",
        InputRegister.S04_O2_1,
        lambda r: r.o2_mg_l,
        noise_abs=0.2,
        noise_rel=0.0,
        low=0.0,
        high=20.0,
        period_s=60.0,
        encode=_scaled(100),
    ),
    SensorSpec(
        "S05",
        InputRegister.S05_O2_2,
        lambda r: r.o2_mg_l,
        noise_abs=0.2,
        noise_rel=0.0,
        low=0.0,
        high=20.0,
        period_s=60.0,
        encode=_scaled(100),
    ),
    SensorSpec(
        "S06",
        InputRegister.S06_SALINITY,
        lambda r: r.salinity_ppt,
        noise_abs=0.0,
        noise_rel=0.005,
        low=0.0,
        high=50.0,
        period_s=300.0,
        encode=_scaled(10),
    ),
    SensorSpec(
        "S08",
        InputRegister.S08_NH3,
        lambda r: r.nh3_mg_l,
        noise_abs=0.0,
        noise_rel=0.025,
        low=0.0,
        high=10.0,
        period_s=6 * 3600.0,
        encode=_scaled(1000),
    ),
    SensorSpec(
        "S13",
        InputRegister.S13_FLOW,
        lambda r: r.flow_l_min,
        noise_abs=0.0,
        noise_rel=0.015,
        low=0.0,
        high=200.0,
        period_s=60.0,
        encode=_scaled(10),
    ),
    SensorSpec(
        "S18",
        InputRegister.S18_POWER,
        lambda r: r.power_w,
        noise_abs=0.0,
        noise_rel=0.01,
        low=0.0,
        high=3000.0,
        period_s=60.0,
        encode=_scaled(1),
    ),
    SensorSpec(
        "S19",
        InputRegister.S19_REAGENT,
        lambda r: r.reagent_pct,
        noise_abs=0.0,
        noise_rel=0.025,
        low=0.0,
        high=100.0,
        period_s=3600.0,
        encode=_scaled(10),
    ),
)


class SensorBank:
    """Les capteurs d'un bassin, avec leur dernière mesure (échantillonneur-bloqueur)."""

    def __init__(self, rng: random.Random, specs: tuple[SensorSpec, ...] = SENSORS) -> None:
        self.rng = rng
        self.specs = specs
        self.values: dict[str, float] = {}
        self._last_sample_s: dict[str, float] = {}

    def spec(self, sensor_id: str) -> SensorSpec:
        for spec in self.specs:
            if spec.id == sensor_id:
                return spec
        raise KeyError(sensor_id)

    def trigger(self, sensor_id: str) -> None:
        """Mesure à la demande : le capteur mesure à la prochaine mise à jour."""
        self.spec(sensor_id)
        self._last_sample_s.pop(sensor_id, None)

    def update(self, reading: Reading, sim_now_s: float) -> dict[InputRegister, int]:
        """Mesure les capteurs arrivés à échéance ; renvoie la valeur brute de chaque registre."""
        for spec in self.specs:
            last = self._last_sample_s.get(spec.id)
            if last is None or sim_now_s - last >= spec.period_s:
                self.values[spec.id] = spec.sample(reading, self.rng)
                self._last_sample_s[spec.id] = sim_now_s
        return {spec.register: spec.encode(self.values[spec.id]) for spec in self.specs}
