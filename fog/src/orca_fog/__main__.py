"""Point d'entrée : `orca-fog` ou `python -m orca_fog`."""

from __future__ import annotations

import asyncio
import logging
import sys

import uvicorn

from orca_fog.app import create_app
from orca_fog.settings import Settings


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
    )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host=settings.http_host,
            port=settings.http_port,
            log_level=settings.log_level,
        )
    )
    if sys.platform == "win32":
        # Sous Windows, uvicorn démarre une ProactorEventLoop, sans `add_reader` : le client MQTT
        # (aiomqtt, sur paho) échouerait à la connexion. On impose une SelectorEventLoop.
        asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
    else:
        server.run()


if __name__ == "__main__":
    main()
