"""Point d'entrée : `orca-fog` ou `python -m orca_fog`."""

from __future__ import annotations

import logging

import uvicorn

from orca_fog.app import create_app
from orca_fog.settings import Settings


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s : %(message)s",
    )
    uvicorn.run(
        create_app(settings),
        host=settings.http_host,
        port=settings.http_port,
        log_level=settings.log_level,
    )


if __name__ == "__main__":
    main()
