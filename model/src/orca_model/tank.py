"""Modèle physique complet d'un bassin : grandeurs, actionneurs et couplages.

Chaque grandeur suit une équation du premier ordre, intégrée exactement sur un pas à
actionneurs constants (voir `relax`) :

- température : relaxation vers le local, chauffage A01 et groupe froid A02 (`thermal`) ;
- O₂ dissous : échange vers la saturation `O2_sat(T, S)`, accéléré par la pompe A04 et
  l'aérateur A03, plus la photosynthèse sous l'éclairage A06, moins la respiration ;
- pH : baisse lente (respiration, nitrification), remontée sous l'éclairage, et doses de
  l'injecteur A05 qui se mélangent en quelques dizaines de minutes ;
- ammoniaque : production continue par les animaux, plus la nourriture d'un repas qui se
  décompose en quelques heures, éliminée par le filtre biologique tant que l'eau y circule ;
- salinité : lente concentration par évaporation ;
- réactif pH : consommé par chaque dose.

Le débit et la consommation électrique se déduisent de l'état des actionneurs.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, fields, replace

from . import thermal
from .oxygen import o2_saturation_mg_l

HOUR_S = 3600.0


def relax(value: float, source: float, rate: float, dt_s: float) -> float:
    """Solution exacte de `dx/dt = source − rate · x` après `dt_s` secondes.

    `source` en unités par seconde, `rate` en 1/s. Sans terme de rappel (`rate` nul), la
    grandeur évolue linéairement.
    """
    if rate <= 0:
        return value + source * dt_s
    equilibrium = source / rate
    return equilibrium + (value - equilibrium) * math.exp(-rate * dt_s)


@dataclass(frozen=True)
class Actuators:
    """État des six actionneurs (coils A01 à A06)."""

    heater: bool = False
    """A01 chauffage."""
    chiller: bool = False
    """A02 groupe froid."""
    aerator: bool = False
    """A03 aérateur."""
    pump: bool = False
    """A04 pompe de circulation."""
    ph_injector: bool = False
    """A05 injecteur de correcteur pH : une dose est en cours d'injection."""
    light: bool = False
    """A06 éclairage."""


DEFAULT_ACTUATORS = Actuators(aerator=True, pump=True)
"""Au démarrage, l'eau circule et est aérée ; le reste attend une commande."""


@dataclass(frozen=True)
class Profile:
    """Valeurs physiques de référence d'un profil de bassin (rapport data, §2.3)."""

    id: str
    label: str
    temperature_c: float
    ph: float
    salinity_ppt: float
    nh3_production_mg_l_h: float


PROFILES: dict[str, Profile] = {
    "A": Profile("A", "Récifal tropical", 26.0, 8.2, 35.0, 0.002),
    "B": Profile("B", "Eau douce tropicale", 26.0, 6.5, 0.2, 0.004),
    "C": Profile("C", "Tempéré méditerranéen", 16.0, 8.1, 37.5, 0.002),
}


@dataclass(frozen=True)
class TankParams:
    """Paramètres physiques d'un bassin. Valeurs par défaut pour 2 000 L."""

    volume_l: float = 2000.0
    tau_h: float = 12.0
    """Constante de temps des échanges thermiques avec le local."""

    heater_power_w: float = 2000.0
    """A01 : puissance électrique, intégralement transmise à l'eau."""
    chiller_cooling_w: float = 1600.0
    """A02 : puissance frigorifique retirée à l'eau."""
    chiller_power_w: float = 640.0
    """A02 : puissance électrique (coefficient de performance 2,5)."""
    aerator_power_w: float = 40.0
    pump_power_w: float = 80.0
    pump_flow_l_min: float = 50.0
    """A04 : débit nominal, soit 1,5 renouvellement du volume par heure."""
    injector_power_w: float = 15.0
    light_power_w: float = 150.0

    o2_k_surface_per_h: float = 0.1
    """Échange d'O₂ par la seule surface, eau immobile."""
    o2_k_pump_per_h: float = 0.3
    o2_k_aerator_per_h: float = 6.0
    """A03 : constante de temps d'une dizaine de minutes (rapport data, §2.4)."""
    o2_respiration_mg_l_h: float = 0.6
    o2_photosynthesis_mg_l_h: float = 0.4

    ph_drift_per_h: float = -0.008
    ph_photosynthesis_per_h: float = 0.012
    ph_dose: float = 0.025
    """A05 : hausse du pH apportée par une dose, une fois mélangée."""
    ph_mixing_min: float = 15.0
    reagent_per_dose_pct: float = 0.5

    nh3_production_mg_l_h: float = 0.002
    nh3_k_biofilter_per_h: float = 0.4
    food_release_per_h: float = 0.5
    """Décomposition de la nourriture d'un repas en ammoniaque : avec le filtre biologique, le pic
    d'ammoniaque arrive 2 à 3 h après le nourrissage."""
    feed_nh3_mg_l: float = 0.06
    """Ammoniaque que libère, au total, la nourriture d'un repas."""
    evaporation_per_day: float = 0.002
    """Concentration relative de la salinité par jour, faute d'appoint en eau douce."""

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if field.name != "ph_drift_per_h" and value < 0:
                raise ValueError(f"{field.name} ne peut pas être négatif")
        for name in ("volume_l", "tau_h", "o2_k_surface_per_h", "ph_mixing_min"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} doit être strictement positif")

    @property
    def heat_capacity_j_per_k(self) -> float:
        return thermal.heat_capacity_j_per_k(self.volume_l)


@dataclass(frozen=True)
class TankState:
    """État physique de l'eau d'un bassin et de son environnement."""

    temperature_c: float
    room_c: float
    """Température du local : non mesurée, modifiée par les incidents (panne de clim)."""
    o2_mg_l: float
    ph: float
    salinity_ppt: float
    nh3_mg_l: float
    reagent_pct: float = 80.0
    ph_unmixed: float = 0.0
    """Part des doses de correcteur pH pas encore mélangée à l'eau."""
    pump_primed: bool = True
    """Pompe amorcée : désamorcée, elle tourne sans faire circuler l'eau (INC-06)."""
    food_mg_l: float = 0.0
    """Nourriture pas encore décomposée, en équivalent ammoniaque."""


def sample_params(
    profile: Profile,
    rng: random.Random,
    volume_l: float = 2000.0,
    spread: float = 0.1,
    **overrides: float,
) -> TankParams:
    """Paramètres d'un bassin, tirés autour des valeurs du profil.

    Les puissances et le débit sont dimensionnés sur le volume ; les coefficients physiques et
    biologiques varient de ±`spread` d'un bassin à l'autre, pour que deux bassins du même profil
    ne soient pas identiques. `overrides` fixe un paramètre sans aléa.
    """

    def vary(value: float) -> float:
        return value * rng.uniform(1.0 - spread, 1.0 + spread)

    base = TankParams()
    scale = volume_l / base.volume_l
    params = TankParams(
        volume_l=volume_l,
        tau_h=vary(base.tau_h),
        heater_power_w=base.heater_power_w * scale,
        chiller_cooling_w=base.chiller_cooling_w * scale,
        chiller_power_w=base.chiller_power_w * scale,
        aerator_power_w=base.aerator_power_w * scale,
        pump_power_w=base.pump_power_w * scale,
        pump_flow_l_min=base.pump_flow_l_min * scale,
        o2_k_surface_per_h=vary(base.o2_k_surface_per_h),
        o2_k_pump_per_h=vary(base.o2_k_pump_per_h),
        o2_k_aerator_per_h=vary(base.o2_k_aerator_per_h),
        o2_respiration_mg_l_h=vary(base.o2_respiration_mg_l_h),
        o2_photosynthesis_mg_l_h=vary(base.o2_photosynthesis_mg_l_h),
        ph_drift_per_h=vary(base.ph_drift_per_h),
        ph_photosynthesis_per_h=vary(base.ph_photosynthesis_per_h),
        ph_dose=base.ph_dose / scale,
        nh3_production_mg_l_h=vary(profile.nh3_production_mg_l_h),
        nh3_k_biofilter_per_h=vary(base.nh3_k_biofilter_per_h),
    )
    return replace(params, **overrides)


def circulating(state: TankState, actuators: Actuators) -> bool:
    """L'eau circule (et traverse le filtre biologique) : pompe en marche et amorcée."""
    return actuators.pump and state.pump_primed


def flow_l_min(params: TankParams, state: TankState, actuators: Actuators) -> float:
    """Débit de circulation (S13)."""
    return params.pump_flow_l_min if circulating(state, actuators) else 0.0


def power_w(params: TankParams, actuators: Actuators) -> float:
    """Consommation électrique des actionneurs en marche (S18)."""
    return (
        params.heater_power_w * actuators.heater
        + params.chiller_power_w * actuators.chiller
        + params.aerator_power_w * actuators.aerator
        + params.pump_power_w * actuators.pump
        + params.injector_power_w * actuators.ph_injector
        + params.light_power_w * actuators.light
    )


def thermal_power_w(params: TankParams, actuators: Actuators) -> float:
    """Puissance thermique nette apportée à l'eau."""
    return params.heater_power_w * actuators.heater - params.chiller_cooling_w * actuators.chiller


def _o2_terms(params: TankParams, state: TankState, actuators: Actuators) -> tuple[float, float]:
    """Source (mg/L/h) et taux de rappel (1/h) de `dO/dt = k · (O_sat − O) + P − R`."""
    k = (
        params.o2_k_surface_per_h
        + params.o2_k_pump_per_h * circulating(state, actuators)
        + params.o2_k_aerator_per_h * actuators.aerator
    )
    biology = params.o2_photosynthesis_mg_l_h * actuators.light - params.o2_respiration_mg_l_h
    saturation = o2_saturation_mg_l(state.temperature_c, state.salinity_ppt)
    return k * saturation + biology, k


def o2_equilibrium_mg_l(params: TankParams, state: TankState, actuators: Actuators) -> float:
    """O₂ dissous vers lequel le bassin tend à actionneurs constants."""
    source, k = _o2_terms(params, state, actuators)
    return max(0.0, source / k)


def nh3_equilibrium_mg_l(params: TankParams) -> float:
    """Ammoniaque d'équilibre, pompe en marche."""
    return params.nh3_production_mg_l_h / params.nh3_k_biofilter_per_h


def initial_state(
    profile: Profile,
    params: TankParams,
    room_c: float = 22.0,
    temperature_c: float | None = None,
    reagent_pct: float = 80.0,
) -> TankState:
    """Bassin stabilisé aux valeurs du profil, avec les actionneurs par défaut."""
    state = TankState(
        temperature_c=profile.temperature_c if temperature_c is None else temperature_c,
        room_c=room_c,
        o2_mg_l=0.0,
        ph=profile.ph,
        salinity_ppt=profile.salinity_ppt,
        nh3_mg_l=nh3_equilibrium_mg_l(params),
        reagent_pct=reagent_pct,
    )
    return replace(state, o2_mg_l=o2_equilibrium_mg_l(params, state, DEFAULT_ACTUATORS))


def dose_ph(params: TankParams, state: TankState) -> TankState:
    """Une impulsion de l'injecteur A05 : une dose de correcteur, si le réactif le permet."""
    if state.reagent_pct < params.reagent_per_dose_pct:
        return state
    return replace(
        state,
        ph_unmixed=state.ph_unmixed + params.ph_dose,
        reagent_pct=state.reagent_pct - params.reagent_per_dose_pct,
    )


def feed(params: TankParams, state: TankState, amount_mg_l: float | None = None) -> TankState:
    """Un nourrissage : nourriture qui se décomposera en `amount_mg_l` d'ammoniaque (un repas
    standard par défaut)."""
    amount = params.feed_nh3_mg_l if amount_mg_l is None else amount_mg_l
    if amount < 0:
        raise ValueError("la quantité de nourriture ne peut pas être négative")
    return replace(state, food_mg_l=state.food_mg_l + amount)


def step(params: TankParams, state: TankState, actuators: Actuators, dt_s: float) -> TankState:
    """État du bassin après `dt_s` secondes, actionneurs constants sur le pas."""
    if dt_s < 0:
        raise ValueError("dt_s ne peut pas être négatif")
    dt_h = dt_s / HOUR_S

    temperature_c = thermal.step(
        state.temperature_c,
        state.room_c,
        thermal_power_w(params, actuators),
        params.tau_h * HOUR_S,
        params.heat_capacity_j_per_k,
        dt_s,
    )

    o2_source, o2_k = _o2_terms(params, state, actuators)
    o2_mg_l = max(0.0, relax(state.o2_mg_l, o2_source / HOUR_S, o2_k / HOUR_S, dt_s))

    mixed = state.ph_unmixed * (1.0 - math.exp(-dt_s / (params.ph_mixing_min * 60.0)))
    ph_rate = params.ph_drift_per_h + params.ph_photosynthesis_per_h * actuators.light
    ph = min(14.0, max(0.0, state.ph + ph_rate * dt_h + mixed))

    # Nourriture décomposée pendant le pas, ajoutée au début du pas : le pas simulé (au plus
    # quelques minutes) est court devant la constante de décomposition (2 h).
    released = state.food_mg_l * (1.0 - math.exp(-params.food_release_per_h * dt_h))
    k_bio = params.nh3_k_biofilter_per_h * circulating(state, actuators)
    nh3_mg_l = max(
        0.0,
        relax(
            state.nh3_mg_l + released,
            params.nh3_production_mg_l_h / HOUR_S,
            k_bio / HOUR_S,
            dt_s,
        ),
    )

    salinity_ppt = state.salinity_ppt * math.exp(params.evaporation_per_day * dt_h / 24.0)

    return replace(
        state,
        temperature_c=temperature_c,
        o2_mg_l=o2_mg_l,
        ph=ph,
        ph_unmixed=state.ph_unmixed - mixed,
        salinity_ppt=salinity_ppt,
        nh3_mg_l=nh3_mg_l,
        food_mg_l=state.food_mg_l - released,
    )
