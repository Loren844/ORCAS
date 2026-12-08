# Serveur de parc (fog)

Reçoit les Rapports de bassin, les historise, gère le cycle de vie des alertes, analyse les
tendances et expose l'API utilisée par l'interface web.

Langage : Python. Voir le [périmètre](../docs/PERIMETRE-POC.md#fog).

## v0 (issue #5)

- s'abonne à `orca/+/+/measurement/+` et écrit chaque mesure dans la table `measurement`
  (`INSERT … ON CONFLICT DO NOTHING` : un message rejoué est sans effet) ;
- au démarrage, charge les bassins de `config/tanks.yaml` dans la table `tank` ;
- `GET /tanks` : chaque bassin avec la dernière mesure de chaque grandeur
  ([contrat](../docs/contracts/fog-api.md)) ; documentation OpenAPI sur `/docs`.

## Lancement

Avec Docker, depuis la racine du dépôt (le service attend la migration de la base) :

```bash
docker compose up -d --build
curl http://localhost:8000/tanks
```

En local, avec le broker et la base de `compose.yml`, sans le fog en conteneur : il occupe le
port 8000 et le même identifiant MQTT (`orca-fog`), et les deux se déconnectent l'un l'autre.

```bash
docker compose up -d mosquitto db-migrate   # ou `docker compose stop fog` s'il tourne déjà
cd fog
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
ORCA_FOG_TANKS_FILE=../config/tanks.yaml .venv/bin/orca-fog
```

En PowerShell :

```powershell
cd fog
python -m venv .venv; .venv\Scripts\pip install -e '.[dev]'
$env:ORCA_FOG_TANKS_FILE="..\config\tanks.yaml"; .venv\Scripts\orca-fog
```

Publier une mesure à la main (avec Windows PowerShell 5.1, écrire `\"` pour chaque `"` du JSON) :

```bash
docker compose exec mosquitto mosquitto_pub -t orca/parc-nice/a1/measurement/temperature -m '{"sensor":"S01","value":26.12,"unit":"°C","timestamp":"2026-12-01T13:20:00.000Z"}'
```

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `ORCA_FOG_MQTT_HOST` | `localhost` | Hôte du broker |
| `ORCA_FOG_MQTT_PORT` | `1883` | Port du broker |
| `ORCA_FOG_DATABASE_URL` | `postgresql://orca:orca-dev@localhost:5432/orca` | Base TimescaleDB |
| `ORCA_FOG_TANKS_FILE` | `config/tanks.yaml` | Déclaration des bassins |
| `ORCA_FOG_HOST`, `ORCA_FOG_PORT` | `0.0.0.0`, `8000` | Écoute HTTP |
| `ORCA_FOG_LOG_LEVEL` | `info` | Niveau de journalisation |

## Développement

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
# PowerShell : .venv\Scripts\ruff check . ; .venv\Scripts\ruff format --check . ; .venv\Scripts\pytest
```

Les tests n'ont besoin ni du broker ni de la base : l'API reçoit un dépôt factice.
