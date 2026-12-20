"""Boucle de simulation : tous les bassins, cadencés par l'horloge simulée."""

from __future__ import annotations

import asyncio
import logging
import random
import time

from orca_model.tank import PROFILES, initial_state, sample_params

from .clock import SimClock, iso_utc
from .config import TankConfig
from .tank import SimulatedTank

log = logging.getLogger(__name__)


def build_tank(config: TankConfig, seed: str, sim_now_s: float) -> SimulatedTank:
    """Bassin simulé : paramètres tirés autour du profil, état initial stabilisé.

    Le tirage dépend de la graine et de l'identifiant du bassin : un même bassin garde les mêmes
    paramètres d'un lancement à l'autre.
    """
    profile = PROFILES[config.profile]
    params = sample_params(
        profile,
        random.Random(f"{seed}:{config.id}:params"),
        volume_l=config.volume_l,
        **config.overrides,
    )
    state = initial_state(
        profile,
        params,
        room_c=config.room_temp_c,
        temperature_c=config.initial_temp_c,
        reagent_pct=config.initial_reagent_pct,
    )
    return SimulatedTank(
        config.id,
        params,
        state,
        random.Random(f"{seed}:{config.id}:noise"),
        sim_now_s=sim_now_s,
        profile=config.profile,
    )


class Simulation:
    """Fait avancer tous les bassins à cadence réelle fixe.

    Le pas réel est fixe ; le pas simulé est l'écart de temps simulé entre deux pas, lu sur
    l'horloge. Le modèle reste ainsi aligné sur l'horloge publiée, même si un pas est en retard.
    """

    def __init__(
        self,
        tanks: list[SimulatedTank],
        clock: SimClock,
        step_s: float = 1.0,
        real_now: float | None = None,
    ) -> None:
        if step_s <= 0:
            raise ValueError("step_s doit être strictement positif")
        self.tanks = tanks
        self.clock = clock
        self.step_s = step_s
        self.sim_now_s = clock.sim_now(real_now)

    def tick(self, real_now: float | None = None) -> None:
        sim_now_s = self.clock.sim_now(real_now)
        dt_s = sim_now_s - self.sim_now_s
        if dt_s <= 0:
            return
        for tank in self.tanks:
            tank.tick(sim_now_s, dt_s)
        self.sim_now_s = sim_now_s

    def log_status(self) -> None:
        log.info("temps simulé %s (×%g)", iso_utc(self.sim_now_s), self.clock.factor)
        for tank in self.tanks:
            s, a = tank.state, tank.actuators
            on = [
                name
                for name, value in (
                    ("chauffage", a.heater),
                    ("froid", a.chiller),
                    ("aérateur", a.aerator),
                    ("pompe", a.pump),
                    ("éclairage", a.light),
                )
                if value
            ]
            log.info(
                "  %-6s T=%.2f °C  O2=%.2f mg/L  pH=%.2f  S=%.1f ‰  NH3=%.3f mg/L  réactif=%.0f %%"
                "  [%s]",
                tank.id,
                s.temperature_c,
                s.o2_mg_l,
                s.ph,
                s.salinity_ppt,
                s.nh3_mg_l,
                s.reagent_pct,
                ", ".join(on) or "tout arrêté",
            )

    async def run(self, log_every_s: float = 30.0) -> None:
        """Enchaîne les pas à cadence fixe, sans dérive, jusqu'à annulation."""
        next_tick = time.monotonic()
        last_log = next_tick
        self.log_status()
        while True:
            self.tick()
            now = time.monotonic()
            if now - last_log >= log_every_s:
                last_log = now
                self.log_status()
            next_tick += self.step_s
            delay = next_tick - time.monotonic()
            if delay < 0:
                # En retard (machine chargée) : on repart de maintenant, sans rafale de rattrapage.
                next_tick = time.monotonic()
                delay = 0.0
            await asyncio.sleep(delay)
