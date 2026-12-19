"""Coupure réseau d'un bassin (INC-07) : `docker network disconnect` / `connect` de son edge.

Le contrôleur du bassin `{tank}` tourne dans le conteneur `orca-edge-{tank}`, relié au réseau de
site `orca_net` (broker, serveur de parc) et au bus de terrain `field_net` (simulateur). Le couper
de `orca_net` reproduit la perte de la liaison vers le parc : il garde ses capteurs et sa
régulation, mais ne publie plus rien (docs/adr/coupure-reseau-par-le-reseau-docker.md).

Le simulateur parle au démon Docker par sa socket, montée dans son conteneur.
"""

from __future__ import annotations

import logging
from typing import Protocol

log = logging.getLogger(__name__)

SITE_NETWORK = "orca_net"
EDGE_CONTAINER = "orca-edge-{tank}"


class NetworkError(RuntimeError):
    """Le démon Docker est injoignable ou a refusé l'opération."""


class NetworkControl(Protocol):
    def set_connected(self, tank: str, connected: bool) -> None: ...


class DockerNetwork:
    """Coupe et rétablit la liaison d'un edge par l'API Docker."""

    def __init__(
        self, network: str = SITE_NETWORK, container_pattern: str = EDGE_CONTAINER
    ) -> None:
        self.network = network
        self.container_pattern = container_pattern
        self._client = None

    def _docker(self):
        if self._client is None:
            try:
                import docker

                self._client = docker.from_env()
            except Exception as e:
                raise NetworkError(f"démon Docker injoignable : {e}") from e
        return self._client

    def set_connected(self, tank: str, connected: bool) -> None:
        container = self.container_pattern.format(tank=tank)
        try:
            network = self._docker().networks.get(self.network)
            if connected:
                network.connect(container)
            else:
                network.disconnect(container)
        except NetworkError:
            raise
        except Exception as e:
            verb = "reconnecter" if connected else "déconnecter"
            raise NetworkError(f"impossible de {verb} {container} de {self.network} : {e}") from e
        log.warning(
            "%s %s %s", container, "reconnecté à" if connected else "déconnecté de", self.network
        )
