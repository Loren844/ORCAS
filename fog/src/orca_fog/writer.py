"""Écritures en base différées, exécutées dans l'ordre où elles ont été demandées."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)


class OrderedWriter:
    """Exécute des écritures en tâche de fond, une à la fois, dans l'ordre de leur demande.

    Le moteur d'alertes et le suivi des commandes changent leur état en mémoire de façon
    synchrone (appelés aussi depuis du code non `async`), puis demandent l'écriture ici : deux
    mises à jour successives d'une même alerte arrivent en base dans le bon ordre. Une écriture
    qui échoue est journalisée ; l'état en mémoire, qui fait foi pour l'interface, reste juste.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    def submit(self, label: str, write: Callable[[], Awaitable[object]]) -> None:
        async def run() -> None:
            async with self._lock:
                try:
                    await write()
                except Exception:
                    log.exception("écriture impossible : %s", label)

        task = asyncio.get_running_loop().create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def flush(self) -> None:
        """Attend la fin des écritures déjà demandées (tests, arrêt du serveur)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks))
