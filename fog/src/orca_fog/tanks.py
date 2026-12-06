"""Lecture de config/tanks.yaml : la liste des bassins que le parc doit afficher."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class TankDef:
    id: str
    profile: str
    label: str | None


@dataclass(frozen=True)
class Park:
    site: str
    tanks: list[TankDef]


def load_park(path: Path) -> Park:
    """Lit le site et les bassins. La validation complète est faite par scripts/gen_compose.py."""
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict) or not isinstance(data.get("tanks"), list):
        raise ValueError(f"{path} : clés « site » et « tanks » attendues")
    tanks = [
        TankDef(id=str(t["id"]), profile=str(t["profile"]), label=t.get("label"))
        for t in data["tanks"]
    ]
    return Park(site=str(data["site"]), tanks=tanks)
