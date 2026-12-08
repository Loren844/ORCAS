# ORCAS (Organisation, Régulation et Contrôle des Aquariums Simulés) : POC

[![CI](https://github.com/Loren844/ORCAS/actions/workflows/ci.yml/badge.svg)](https://github.com/Loren844/ORCAS/actions/workflows/ci.yml)

Projet de SI5 Polytech Nice Sophia, spécialité IoT & CPS.
Lorenzo Baladier, Marius Barbaud.

ORCA surveille et régule les bassins d'un aquarium public. Ce dépôt contient le POC : les bassins,
capteurs et actionneurs sont simulés, le contrôleur de bassin, le serveur de parc et l'interface
web sont développés.

![Architecture du POC](docs/figures/architecture-poc.png)

## Composants

| Dossier | Rôle | Technologies |
|---|---|---|
| [`simulator/`](simulator/) | Bassins simulés, capteurs et actionneurs en Modbus TCP, injection d'incidents | Python, pymodbus, FastAPI |
| [`edge/`](edge/) | Contrôleur de bassin (un conteneur par bassin) | Rust, tokio, tokio-modbus, rumqttc, SQLite |
| [`fog/`](fog/) | Serveur de parc : ingestion, alertes, analyse, API | Python, FastAPI, TimescaleDB |
| `twin/` | Jumeau numérique de chaque bassin : recalage, prévision, « et si » | Python |
| [`model/`](model/) | Modèle physique partagé par le simulateur et le jumeau | Python |
| [`web/`](web/) | Interface de supervision et console d'incidents | TypeScript, React, Vite |
| [`docs/`](docs/) | Rapports de conception, schéma d'architecture | LaTeX |

Les composants communiquent par MQTT (broker Mosquitto).

## Démarrage

Prérequis : Docker avec Compose, Python 3.11+ et PyYAML (`pip install pyyaml`, ou `uv run`).

```sh
cp .env.example .env                  # une fois
docker compose up -d                  # broker, base, migrations
python scripts/gen_compose.py         # génère compose.tanks.yml depuis config/tanks.yaml
docker compose -f compose.yml -f compose.tanks.yml up -d --build   # + le simulateur et un contrôleur par bassin
docker compose exec mosquitto mosquitto_sub -t 'orca/#' -v         # Ctrl+C pour quitter
```

Pour une démonstration rapide, mettre `ORCA_EDGE_POLL_PERIOD_S=5` dans `.env` avant la commande
`up` : une température par bassin toutes les 5 s au lieu de 60 s. Les mesures arrivent ensuite sur
<http://localhost:8000/tanks>, et dans l'interface (voir [`web/`](web/README.md)).

Les bassins se déclarent dans [`config/tanks.yaml`](config/tanks.yaml), les seuils dans
[`config/profiles.yaml`](config/profiles.yaml). Après une modification de `tanks.yaml`, relancer
`gen_compose.py` puis la commande `up`. Pour repartir d'une base vide : `docker compose down -v`.

## Documentation

- [Périmètre du POC](docs/PERIMETRE-POC.md) : capteurs, fonctions par composant, jumeau numérique, jeux de données, incidents
- [Rapport d'architecture](docs/ORCA-rapport-archi-BALADIER-BARBAUD.pdf)
- [Rapport Data Ingestion Pipeline](docs/ORCA-rapport-data-BALADIER-BARBAUD.pdf)
- [Contrats d'interface](docs/contracts/) : topics MQTT, Rapport de bassin, carte Modbus, API d'incidents
- [Décisions d'architecture](docs/adr/) (ADR)

## Planning

Six séances de 4 h. Chaque séance correspond à un milestone GitHub. Les issues sont réparties sur
deux pistes :

- `terrain` : simulateur et contrôleur de bassin
- `supervision` : serveur de parc et interface web

| Séance | Contenu | Livrable | Issues |
|---|---|---|---|
| S1 | Contrats d'interface, simulateur v0, edge v0, infrastructure, fog et interface v0 | Une température simulée affichée dans l'interface | #1 à #5 |
| S2 | Toutes les grandeurs, prétraitement et qualification, Rapport de bassin, ingestion, vues temps réel, CI | Les 6 bassins en direct, chaque mesure avec sa qualité | #6 à #11 |
| S3 | Machine d'états, régulation, tampon local, alertes, API d'incidents, console d'incidents | INC-03 à 07, 09 et 10 jouables | #12 à #17 |
| S4 | Modèle local à l'edge, vérification des commandes, historique 30 jours, analyse de tendance, jumeau numérique (recalage), jeux de données | INC-01, 02 et 08 jouables, historique consultable, paramètres du jumeau recalés | #18 à #22, #32, #33 |
| S5 | Vue 3D, configuration des seuils, scénarios de démo, rôles, prévision et « et si » du jumeau ; notifications et délestage en optionnel | Démo complète | #23 à #28, #34 |
| S6 | Tests de bout en bout, documentation | Dépôt finalisé | #29, #30 |

## Conventions

Branches, commits, pull requests et revue croisée : voir [CONTRIBUTING.md](CONTRIBUTING.md).
Messages de commit au format [Conventional Commits](https://www.conventionalcommits.org/fr/),
avec le numéro de l'issue. Exemple : `feat(edge): filtre médian (#7)`.
