# Modèle physique

Bibliothèque Python qui décrit l'évolution de l'eau d'un bassin sous l'effet de ses actionneurs.
Elle est utilisée par le [simulateur](../simulator/README.md) pour jouer le monde physique, et le
sera par le jumeau numérique pour prévoir et recaler.

Pure : pas d'entrée / sortie, pas d'horloge, pas d'aléa caché. Chaque fonction prend un état et
un pas de temps et renvoie un nouvel état.

## Développement

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```
