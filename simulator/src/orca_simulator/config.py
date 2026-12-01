"""Lecture de `config/tanks.yaml` : les bassins à simuler.

    site: parc-nice
    simulator:            # valeurs communes à tous les bassins
      volume_l: 2000
      room_temp_c: 22.0
    tanks:
      - id: a1
        profile: A
        simulator: {initial_temp_c: 26.0}   # surcharge pour ce bassin

L'ordre de la liste fixe l'index du bassin, donc son port Modbus (`5020 + index`).

Paramètres reconnus sous `simulator` : `volume_l`, `room_temp_c`, `initial_temp_c`,
`initial_reagent_pct`, et tout champ de `orca_model.tank.TankParams` (`tau_h`,
`heater_power_w`…), qui fixe alors ce paramètre sans tirage aléatoire.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml
from orca_model.tank import PROFILES, TankParams

ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

TANK_KEYS = {"volume_l", "room_temp_c", "initial_temp_c", "initial_reagent_pct"}
PARAM_KEYS = {f.name for f in fields(TankParams)} - {"volume_l"}


class ConfigError(Exception):
    """Configuration des bassins invalide."""


@dataclass(frozen=True)
class TankConfig:
    id: str
    index: int
    profile: str
    label: str = ""
    volume_l: float = 2000.0
    room_temp_c: float = 22.0
    initial_temp_c: float | None = None
    initial_reagent_pct: float = 80.0
    overrides: dict[str, float] = field(default_factory=dict)
    """Paramètres physiques fixés par la configuration."""


@dataclass(frozen=True)
class ParkConfig:
    site: str
    tanks: tuple[TankConfig, ...]

    def tank(self, tank_id: str) -> TankConfig:
        for tank in self.tanks:
            if tank.id == tank_id:
                return tank
        known = ", ".join(t.id for t in self.tanks)
        raise ConfigError(f"bassin « {tank_id} » absent de la configuration (connus : {known})")


def _check_id(kind: str, value: Any) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ConfigError(f"{kind} « {value} » invalide : minuscules, chiffres et tirets")
    return value


def _number(where: str, key: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ConfigError(f"{where} : {key} doit être un nombre")
    return float(value)


def _simulator_params(common: Any, own: Any, tank_id: str) -> dict[str, float]:
    merged: dict[str, float] = {}
    for source, where in ((common, "simulator"), (own, f"tanks[{tank_id}].simulator")):
        if source is None:
            continue
        if not isinstance(source, dict):
            raise ConfigError(f"{where} : un objet est attendu")
        for key, value in source.items():
            if key not in TANK_KEYS | PARAM_KEYS:
                raise ConfigError(f"{where} : paramètre de simulateur inconnu « {key} »")
            merged[key] = _number(where, key, value)
    return merged


def parse(data: Any) -> ParkConfig:
    if not isinstance(data, dict):
        raise ConfigError("un objet YAML est attendu à la racine")
    site = _check_id("site", data.get("site"))
    tanks = data.get("tanks")
    if not isinstance(tanks, list) or not tanks:
        raise ConfigError("tanks : une liste non vide de bassins est attendue")

    result: list[TankConfig] = []
    seen: set[str] = set()
    for index, tank in enumerate(tanks):
        if not isinstance(tank, dict):
            raise ConfigError(f"tanks[{index}] : un objet est attendu")
        tank_id = _check_id(f"tanks[{index}].id", tank.get("id"))
        if tank_id in seen:
            raise ConfigError(f"bassin « {tank_id} » déclaré deux fois")
        seen.add(tank_id)
        profile = tank.get("profile")
        if profile not in PROFILES:
            raise ConfigError(
                f"bassin {tank_id} : profil « {profile} » inconnu "
                f"(profils : {', '.join(sorted(PROFILES))})"
            )
        params = _simulator_params(data.get("simulator"), tank.get("simulator"), tank_id)
        tank_values = {k: v for k, v in params.items() if k in TANK_KEYS}
        overrides = {k: v for k, v in params.items() if k in PARAM_KEYS}
        result.append(
            TankConfig(
                id=tank_id,
                index=index,
                profile=profile,
                label=str(tank.get("label", "")),
                overrides=overrides,
                **tank_values,
            )
        )
    return ParkConfig(site=site, tanks=tuple(result))


def load(path: Path) -> ParkConfig:
    try:
        with path.open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except OSError as e:
        raise ConfigError(f"{path} : lecture impossible ({e.strerror})") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"{path} : YAML invalide ({e})") from e
    try:
        return parse(data)
    except ConfigError as e:
        raise ConfigError(f"{path} : {e}") from e
