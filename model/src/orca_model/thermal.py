"""Modèle thermique du premier ordre d'un bassin.

    dT/dt = (T_local − T) / τ + P / C

L'eau relaxe vers la température du local avec la constante de temps τ ; les actionneurs
injectent une puissance thermique nette P (chauffage positif, groupe froid négatif) dans une
capacité thermique C. À puissance constante sur un pas, l'équation a une solution exacte,
utilisée pour l'intégration : le pas n'a donc aucune limite de stabilité, ce qui permet
d'accélérer l'horloge simulée sans faire diverger le modèle.

    T_eq = T_local + P · τ / C
    T(t + dt) = T_eq + (T(t) − T_eq) · exp(−dt / τ)
"""

from __future__ import annotations

import math

WATER_HEAT_CAPACITY_J_PER_L_K = 4186.0
"""Capacité thermique volumique de l'eau, en J/(L·K)."""


def heat_capacity_j_per_k(volume_l: float) -> float:
    """Capacité thermique C d'un volume d'eau, en J/K."""
    return volume_l * WATER_HEAT_CAPACITY_J_PER_L_K


def equilibrium_c(room_c: float, power_w: float, tau_s: float, capacity_j_per_k: float) -> float:
    """Température d'équilibre de l'eau sous une puissance thermique nette constante."""
    return room_c + power_w * tau_s / capacity_j_per_k


def step(
    temperature_c: float,
    room_c: float,
    power_w: float,
    tau_s: float,
    capacity_j_per_k: float,
    dt_s: float,
) -> float:
    """Température de l'eau après `dt_s` secondes, puissance constante sur le pas."""
    if dt_s < 0:
        raise ValueError("dt_s ne peut pas être négatif")
    if tau_s <= 0 or capacity_j_per_k <= 0:
        raise ValueError("tau_s et capacity_j_per_k doivent être strictement positifs")
    t_eq = equilibrium_c(room_c, power_w, tau_s, capacity_j_per_k)
    return t_eq + (temperature_c - t_eq) * math.exp(-dt_s / tau_s)
