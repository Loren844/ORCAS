"""Point d'entrée : `python -m orca_simulator` ou `orca-simulator`.

Simule les bassins de `config/tanks.yaml`, un serveur Modbus TCP par bassin sur le port
`5020 + index`, publie l'horloge simulée si un broker MQTT est indiqué, et sert l'API
d'incidents en HTTP (port 8100 par défaut).

Chaque option peut aussi être fournie par une variable d'environnement `ORCA_SIM_*`.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

import uvicorn

from .api import ChaosController, create_api
from .clock import ClockPublisher, SimClock, check_factor
from .config import ConfigError, load
from .modbus_map import BASE_PORT
from .network import SITE_NETWORK, DockerNetwork
from .server import create_server
from .simulation import Simulation, build_tank

log = logging.getLogger("orca_simulator")


def _env(name: str, default: str) -> str:
    return os.environ.get(f"ORCA_SIM_{name}", default)


def _factor(value: str) -> float:
    try:
        return check_factor(float(value))
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def _sim_start(value: str) -> float:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"date ISO 8601 attendue : {value}") from e
    if moment.tzinfo is None:
        raise argparse.ArgumentTypeError("préciser le fuseau, par exemple 2026-12-01T08:00:00Z")
    return moment.timestamp()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="orca-simulator",
        description="Simulateur ORCA : les bassins de config/tanks.yaml en Modbus TCP.",
    )
    parser.add_argument(
        "--tanks-file",
        type=Path,
        default=Path(_env("TANKS_FILE", "config/tanks.yaml")),
        help="configuration des bassins",
    )
    parser.add_argument(
        "--tank",
        default=_env("TANK", ""),
        help="ne simuler que ces bassins (identifiants séparés par des virgules)",
    )
    parser.add_argument("--host", default=_env("HOST", "0.0.0.0"))
    parser.add_argument(
        "--base-port",
        type=int,
        default=int(_env("BASE_PORT", str(BASE_PORT))),
        help="port Modbus du bassin d'index 0",
    )
    parser.add_argument(
        "--step", type=float, default=float(_env("STEP_S", "1.0")), help="pas réel, en s"
    )
    parser.add_argument(
        "--time-factor",
        type=_factor,
        default=_factor(_env("TIME_FACTOR", "1")),
        help="facteur de l'horloge simulée (×1 à ×600)",
    )
    parser.add_argument(
        "--sim-start",
        type=_sim_start,
        default=_sim_start(_env("SIM_START", "")) if _env("SIM_START", "") else None,
        help="temps simulé au démarrage, ISO 8601 (maintenant par défaut)",
    )
    parser.add_argument(
        "--seed", default=_env("SEED", "orca"), help="graine des paramètres et du bruit"
    )
    parser.add_argument(
        "--mqtt-host",
        default=_env("MQTT_HOST", ""),
        help="broker où publier l'horloge (aucune publication si vide)",
    )
    parser.add_argument("--mqtt-port", type=int, default=int(_env("MQTT_PORT", "1883")))
    parser.add_argument(
        "--api-port",
        type=int,
        default=int(_env("API_PORT", "8100")),
        help="port HTTP de l'API d'incidents (0 : pas d'API)",
    )
    parser.add_argument(
        "--site-network",
        default=_env("SITE_NETWORK", SITE_NETWORK),
        help="réseau Docker dont l'API d'incidents déconnecte un edge (INC-07)",
    )
    parser.add_argument("--log-level", default=_env("LOG_LEVEL", "INFO"))
    return parser.parse_args(argv)


async def serve(args: argparse.Namespace) -> None:
    park = load(args.tanks_file)
    wanted = [t.strip() for t in args.tank.split(",") if t.strip()]
    configs = [park.tank(t) for t in wanted] if wanted else list(park.tanks)

    clock = SimClock.start(args.time_factor, args.sim_start)
    sim_now = clock.sim_now()
    tanks = [build_tank(config, args.seed, sim_now) for config in configs]
    simulation = Simulation(tanks, clock, step_s=args.step)

    servers = []
    for config, tank in zip(configs, tanks, strict=True):
        port = args.base_port + config.index
        servers.append(create_server(tank.registers, args.host, port))
        log.info(
            "bassin %s (profil %s) : Modbus TCP sur %s:%d", tank.id, config.profile, args.host, port
        )

    publisher = None
    if args.mqtt_host:
        publisher = ClockPublisher(args.mqtt_host, args.mqtt_port, clock, [t.id for t in tanks])
        log.info("horloge publiée sur %s:%d", args.mqtt_host, args.mqtt_port)
    else:
        log.info("pas de broker MQTT : horloge non publiée")

    api = None
    if args.api_port:
        chaos = ChaosController(simulation, DockerNetwork(args.site_network), publisher)
        api = uvicorn.Server(
            uvicorn.Config(
                create_api(chaos),
                host=args.host,
                port=args.api_port,
                log_level=args.log_level.lower(),
                lifespan="off",
            )
        )
        log.info(
            "API d'incidents sur http://%s:%d (documentation : /docs)", args.host, args.api_port
        )

    try:
        async with asyncio.TaskGroup() as group:
            for server in servers:
                group.create_task(server.serve_forever())
            group.create_task(simulation.run())
            if api is not None:
                group.create_task(api.serve())
    finally:
        if publisher is not None:
            publisher.close()


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(
        level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    try:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(serve(args))
    except ConfigError as e:
        print(f"erreur : {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
