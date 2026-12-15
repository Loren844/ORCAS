"""Configuration du serveur de parc, lue dans les variables d'environnement `ORCA_FOG_*`."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    database_url: str = "postgresql://orca:orca-dev@localhost:5432/orca"
    tanks_file: Path = Path("config/tanks.yaml")
    """Déclaration des bassins (config/tanks.yaml), chargée dans la table `tank` au démarrage."""
    report_schema_file: Path = Path("docs/contracts/rapport-de-bassin.schema.json")
    """JSON Schema du Rapport de bassin, contre lequel chaque rapport reçu est validé."""
    http_host: str = "0.0.0.0"
    http_port: int = 8000
    log_level: str = "info"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        default = cls()
        return cls(
            mqtt_host=env.get("ORCA_FOG_MQTT_HOST", default.mqtt_host),
            mqtt_port=int(env.get("ORCA_FOG_MQTT_PORT", default.mqtt_port)),
            database_url=env.get("ORCA_FOG_DATABASE_URL", default.database_url),
            tanks_file=Path(env.get("ORCA_FOG_TANKS_FILE", default.tanks_file)),
            report_schema_file=Path(
                env.get("ORCA_FOG_REPORT_SCHEMA_FILE", default.report_schema_file)
            ),
            http_host=env.get("ORCA_FOG_HOST", default.http_host),
            http_port=int(env.get("ORCA_FOG_PORT", default.http_port)),
            log_level=env.get("ORCA_FOG_LOG_LEVEL", default.log_level).lower(),
        )
