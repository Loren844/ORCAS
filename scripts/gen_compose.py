#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""Génère `compose.tanks.yml` à partir de `config/tanks.yaml`.

Le fichier généré déclare :
  - `simulator` : un seul simulateur pour tous les bassins, un serveur Modbus TCP par bassin,
    joignable sur `field_net` sous l'alias `sim-<id>` ;
  - `edge-<id>` : un contrôleur par bassin, sur `orca_net` et `field_net`, avec son volume
    `edge-<id>-data` (base SQLite locale, qui survit au redémarrage du conteneur).

Le fichier ne se lance pas seul : il réutilise les réseaux et le broker de `compose.yml`.

    python scripts/gen_compose.py        # ou : uv run scripts/gen_compose.py
    docker compose -f compose.yml -f compose.tanks.yml up -d --build

Le port Modbus d'un bassin est `5020 + index` (ordre de `config/tanks.yaml`), comme le fixe
`docs/contracts/modbus-map.md`.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent

BASE_PORT = 5020
"""Port Modbus du bassin d'index 0 (docs/contracts/modbus-map.md)."""
MQTT_PORT = 1883
"""Port du broker sur `orca_net` (le port publié sur l'hôte n'intervient pas ici)."""

ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

HEADER = """\
# Fichier généré par scripts/gen_compose.py à partir de config/tanks.yaml : ne pas modifier.
# À lancer avec compose.yml, dont il utilise le broker et les réseaux :
#   docker compose -f compose.yml -f compose.tanks.yml up -d --build

"""


class ConfigError(Exception):
    """Configuration des bassins invalide."""


def load_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except OSError as e:
        raise ConfigError(f"{path} : lecture impossible ({e.strerror})") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"{path} : YAML invalide ({e})") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path} : un objet YAML est attendu à la racine")
    return data


def check_id(kind: str, value: Any) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ConfigError(
            f"{kind} « {value} » invalide : minuscules, chiffres et tirets, sans espace "
            "(docs/contracts/README.md)"
        )
    return value


def build_services(tanks_cfg: dict[str, Any], profile_ids: set[str]) -> dict[str, Any]:
    site = check_id("site", tanks_cfg.get("site"))
    tanks = tanks_cfg.get("tanks")
    if not isinstance(tanks, list) or not tanks:
        raise ConfigError("tanks : une liste non vide de bassins est attendue")

    edges: dict[str, Any] = {}
    aliases: list[str] = []
    ports: list[int] = []
    seen: set[str] = set()
    for index, tank in enumerate(tanks):
        if not isinstance(tank, dict):
            raise ConfigError(f"tanks[{index}] : un objet est attendu")
        tank_id = check_id(f"tanks[{index}].id", tank.get("id"))
        if tank_id in seen:
            raise ConfigError(f"bassin « {tank_id} » déclaré deux fois")
        seen.add(tank_id)
        profile = tank.get("profile")
        if profile not in profile_ids:
            raise ConfigError(
                f"bassin {tank_id} : profil « {profile} » absent de config/profiles.yaml "
                f"(profils connus : {', '.join(sorted(profile_ids))})"
            )

        port = BASE_PORT + index
        ports.append(port)
        aliases.append(f"sim-{tank_id}")
        edges[f"edge-{tank_id}"] = {
            "build": {"context": "./edge"},
            "image": "orca/edge:dev",
            "container_name": f"orca-edge-{tank_id}",
            "restart": "unless-stopped",
            "environment": {
                "ORCA_EDGE_SITE": site,
                "ORCA_EDGE_TANK": tank_id,
                # Alias du simulateur sur field_net : chaque contrôleur vise « son » équipement.
                "ORCA_EDGE_MODBUS_HOST": f"sim-{tank_id}",
                "ORCA_EDGE_MODBUS_PORT": str(port),
                "ORCA_EDGE_MQTT_HOST": "mosquitto",
                "ORCA_EDGE_MQTT_PORT": str(MQTT_PORT),
                "ORCA_EDGE_TICK_S": "${ORCA_EDGE_TICK_S:-0.05}",
                "ORCA_EDGE_NH3_WATCH_MG_L": "${ORCA_EDGE_NH3_WATCH_MG_L:-}",
                "ORCA_EDGE_LOG_LEVEL": "${ORCA_EDGE_LOG_LEVEL:-info}",
            },
            "volumes": [f"edge-{tank_id}-data:/var/lib/orca-edge"],
            "depends_on": {
                "mosquitto": {"condition": "service_healthy"},
                "simulator": {"condition": "service_healthy"},
            },
            # orca_net : liaison avec le fog (coupée par l'API d'incidents, INC-07).
            # field_net : bus de terrain, jamais coupé.
            "networks": ["orca_net", "field_net"],
        }

    # Sain quand les serveurs Modbus de tous les bassins acceptent une connexion.
    probe = f"import socket; [socket.create_connection(('127.0.0.1', p), 2).close() for p in {ports}]"
    # Un seul simulateur pour tous les bassins : une horloge, un local commun (INC-08), une API
    # d'incidents. Il lit config/tanks.yaml lui-même et ouvre un serveur Modbus par bassin.
    simulator = {
        "build": {"context": ".", "dockerfile": "simulator/Dockerfile"},
        "image": "orca/simulator:dev",
        "container_name": "orca-simulator",
        "restart": "unless-stopped",
        # root : accès à la socket Docker pour couper le réseau d'un edge (INC-07).
        # Voir docs/adr/coupure-reseau-par-le-reseau-docker.md.
        "user": "root",
        "environment": {
            "ORCA_SIM_TANKS_FILE": "/config/tanks.yaml",
            "ORCA_SIM_HOST": "0.0.0.0",
            "ORCA_SIM_BASE_PORT": str(BASE_PORT),
            "ORCA_SIM_TIME_FACTOR": "${ORCA_SIM_TIME_FACTOR:-1}",
            "ORCA_SIM_SEED": "${ORCA_SIM_SEED:-orca}",
            "ORCA_SIM_MQTT_HOST": "mosquitto",
            "ORCA_SIM_MQTT_PORT": str(MQTT_PORT),
            "ORCA_SIM_LOG_LEVEL": "${ORCA_SIM_LOG_LEVEL:-INFO}",
            "ORCA_SIM_API_PORT": "8100",
            "ORCA_SIM_SITE_NETWORK": "orca_net",
        },
        # API d'incidents, appelée par la console de l'interface : hôte local seulement.
        "ports": ["127.0.0.1:${ORCA_SIM_API_PORT:-8100}:8100"],
        "volumes": [
            "./config/tanks.yaml:/config/tanks.yaml:ro",
            "/var/run/docker.sock:/var/run/docker.sock",
        ],
        "depends_on": {"mosquitto": {"condition": "service_healthy"}},
        "networks": {
            # field_net : un alias par bassin, comme autant d'équipements Modbus distincts.
            "field_net": {"aliases": aliases},
            # orca_net : publication de l'horloge simulée, puis API d'incidents.
            "orca_net": {},
        },
        "healthcheck": {
            "test": [
                "CMD",
                "python",
                "-c",
                probe,
            ],
            "interval": "5s",
            "timeout": "5s",
            "retries": 5,
            "start_period": "5s",
        },
    }
    return {"simulator": simulator, **edges}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tanks", type=Path, default=ROOT / "config" / "tanks.yaml")
    parser.add_argument("--profiles", type=Path, default=ROOT / "config" / "profiles.yaml")
    parser.add_argument("--output", type=Path, default=ROOT / "compose.tanks.yml")
    args = parser.parse_args(argv)

    try:
        tanks_cfg = load_yaml(args.tanks)
        profiles_cfg = load_yaml(args.profiles)
        profiles = profiles_cfg.get("profiles")
        if not isinstance(profiles, dict) or not profiles:
            raise ConfigError(f"{args.profiles} : la clé « profiles » est absente ou vide")
        services = build_services(tanks_cfg, {str(p) for p in profiles})
    except ConfigError as e:
        print(f"erreur : {e}", file=sys.stderr)
        return 1

    volumes = {f"edge-{tank['id']}-data": {} for tank in tanks_cfg["tanks"]}
    document = yaml.safe_dump(
        {"services": services, "volumes": volumes},
        sort_keys=False,
        allow_unicode=True,
        width=100,
    )
    args.output.write_text(HEADER + document, encoding="utf-8")

    print(f"{args.output} : {len(services) - 1} bassins, un simulateur")
    for index, tank in enumerate(tanks_cfg["tanks"]):
        print(f"  {tank['id']:<10} profil {tank['profile']}  Modbus :{BASE_PORT + index}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
