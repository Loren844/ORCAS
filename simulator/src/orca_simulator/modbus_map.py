"""Carte Modbus d'un bassin, d'après `docs/contracts/modbus-map.md` (version 2)."""

from __future__ import annotations

from enum import IntEnum

MODBUS_MAP_VERSION = 2
UNIT_ID = 1
BASE_PORT = 5020
"""Port du bassin d'index i (ordre de `config/tanks.yaml`) : `BASE_PORT + i`."""

SENTINEL = 0xFFFF
"""Valeur renvoyée par un capteur en défaut."""
RAW_MAX = 0xFFFE
"""Plus grande valeur brute valide : `0xFFFF` est réservé à la sentinelle."""


class InputRegister(IntEnum):
    """Adresses des *input registers* (capteurs)."""

    S01_TEMPERATURE_1 = 0
    S02_TEMPERATURE_2 = 1
    S03_PH = 2
    S04_O2_1 = 3
    S05_O2_2 = 4
    S06_SALINITY = 5
    S08_NH3 = 6
    S13_FLOW = 7
    S18_POWER = 8
    S19_REAGENT = 9


class Coil(IntEnum):
    """Adresses des *coils* (actionneurs)."""

    A01_HEATER = 0
    A02_CHILLER = 1
    A03_AERATOR = 2
    A04_PUMP = 3
    A05_PH_INJECTOR = 4
    A06_LIGHT = 5
    S08_TRIGGER = 6
    """Mesure d'ammoniaque à la demande : écrire 1 déclenche une mesure de S08 au pas suivant,
    puis le simulateur remet le *coil* à 0."""


INPUT_REGISTER_COUNT = len(InputRegister)
COIL_COUNT = len(Coil)


def clamp_raw(raw: float) -> int:
    """Entier non signé sur 16 bits, écrêté : jamais la sentinelle, réservée aux défauts."""
    return max(0, min(RAW_MAX, round(raw)))


def celsius_to_fahrenheit(temperature_c: float) -> float:
    return temperature_c * 9 / 5 + 32


def encode_temperature_s01(temperature_c: float) -> int:
    """S01 : centièmes de °C."""
    return clamp_raw(temperature_c * 100)


def decode_temperature_s01(raw: int) -> float:
    """Conversion de l'ACL pour S01 : `raw / 100`, en °C."""
    return raw / 100


def encode_temperature_s02(temperature_c: float) -> int:
    """S02 : dixièmes de **°F** (sonde d'un autre constructeur)."""
    return clamp_raw(celsius_to_fahrenheit(temperature_c) * 10)


def decode_temperature_s02(raw: int) -> float:
    """Conversion de l'ACL pour S02 : `(raw / 10 − 32) × 5/9`, en °C."""
    return (raw / 10 - 32) * 5 / 9
