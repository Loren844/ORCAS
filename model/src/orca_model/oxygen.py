"""Solubilité de l'oxygène dans l'eau."""

from __future__ import annotations

SALINITY_FACTOR_PER_PPT = 0.0055
"""Baisse relative de la solubilité par ‰ de salinité (≈ −19 % pour l'eau de mer à 35 ‰)."""


def o2_saturation_mg_l(temperature_c: float, salinity_ppt: float = 0.0) -> float:
    """Concentration d'O₂ dissous à saturation sous 1 atm, en mg/L.

    Polynôme usuel pour l'eau douce entre 0 et 40 °C (14,6 mg/L à 0 °C, 8,1 à 26 °C, 7,0 à 35 °C),
    corrigé linéairement par la salinité. Précision de l'ordre de 2 %, largement suffisante
    devant celle des sondes (±0,4 mg/L).
    """
    t = min(max(temperature_c, 0.0), 40.0)
    fresh = 14.652 - 0.41022 * t + 0.007991 * t**2 - 0.000077774 * t**3
    factor = max(0.0, 1.0 - SALINITY_FACTOR_PER_PPT * max(salinity_ppt, 0.0))
    return fresh * factor
