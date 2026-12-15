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

## Rapport de bassin, présence et temps réel (issue #9)

- s'abonne à `orca/+/+/report`, valide chaque rapport contre
  [le schéma](../docs/contracts/rapport-de-bassin.schema.json) et l'écrit dans `tank_report`, ses
  agrégats dans `measurement_agg`, en `INSERT … ON CONFLICT DO NOTHING` sur `(tank, window_start)` :
  un rapport rejoué n'est stocké qu'une fois ;
- double horodatage : `window_end` (mesure, posé par le contrôleur) et `received_at` (réception par
  le fog), tous deux en temps simulé. `received_at` est calculé avec l'horloge `orca/sim/clock` ;
  l'écart `received_at − window_end` mesure le retard de transmission, par exemple la durée d'une
  coupure pour un rapport rejoué par le tampon ;
- contrôle de `identity.seq` par bassin ([sequence.py](src/orca_fog/sequence.py)) : `seq` suivant
  accepté ; trou signalé dans les logs (et accepté s'il est comblé plus tard) ; `seq` déjà dépassé
  avec le même `boot_id` : doublon ignoré s'il s'agit du même rapport, sinon rejeu suspect rejeté ;
- présence : `orca/+/+/presence` (`{"online": …}`, *Last Will*), et `HORS LIGNE` (`timeout`)
  après 3 périodes de rapport (15 min simulées) sans rapport ; un rapport valide, même doublon,
  compte comme signe de vie ;
- WebSocket `/ws` : `snapshot` à la connexion, puis chaque nouveau rapport et chaque changement de
  présence ([contrat](../docs/contracts/fog-api.md#websocket-ws)). Un rapport rejoué en retard
  est historisé mais pas diffusé s'il est plus ancien que le dernier rapport connu du bassin ;
- au démarrage, relit en base le dernier rapport de chaque bassin et l'état de séquence.

Le fog suit le temps simulé de la base : si le simulateur repart d'un temps simulé déjà couvert
(nouveau `docker compose up` sans `--sim-start`), les fenêtres déjà en base sont rejetées
(« la fenêtre est déjà en base »). Repartir d'une base vide : `docker compose down -v`.

Écart mesure / réception des derniers rapports :

```bash
docker exec orca-timescaledb psql -U orca -c \
  "SELECT tank, seq, window_end, received_at - window_end AS ecart
   FROM tank_report ORDER BY received_at DESC LIMIT 10"
```

## Alertes et commandes (issue #15)

- moteur d'alertes ([alerts.py](src/orca_fog/alerts.py)) : une alerte par **cause** et par
  bassin tant qu'elle n'est pas close (index unique partiel en base) ; confirmation avant
  ouverture, ré-émission au plus toutes les 15 min simulées, aggravation émise tout de suite
  (EX-A06) ; cycle `OUVERTE` → `ACQUITTEE` → `CLOSE`, close quand la cause a disparu et que
  l'alerte est acquittée ;
- causes : alertes de l'edge sur `orca/+/+/alert/+` (journalisées sans doublon dans
  `alert_event`), qualité `INVALIDE` / `SUSPECTE` d'une grandeur sur 2 rapports consécutifs,
  contrôleur `HORS LIGNE`. Les franchissements de seuil viennent de l'edge (#12) : le fog ne les
  recalcule pas ;
- commandes ([commands.py](src/orca_fog/commands.py)) : `POST /tanks/{tank}/commands` publie en
  QoS 2 sur `command/{actuator}` avec un identifiant, `issued_at` (temps simulé) et `ttl` ; la
  réponse de l'edge (`command/+/ack`) ou l'expiration met la commande à jour ;
- API : `GET /alerts`, `POST /alerts/{id}/ack`, `POST|GET /tanks/{tank}/commands`,
  `GET /commands/{id}` ; WebSocket : messages `alert` et `command`, alertes non closes dans le
  `snapshot` ([contrat](../docs/contracts/fog-api.md)).

Envoyer une commande et simuler la réponse de l'edge :

```bash
curl -X POST localhost:8000/tanks/a1/commands -H 'Content-Type: application/json' \
  -d '{"actuator":"A01","mode":"MANUEL","value":27.0,"requested_by":"tech"}'
docker exec orca-mosquitto mosquitto_pub -q 2 -t orca/parc-nice/a1/command/A01/ack \
  -m '{"id":"<id renvoyé>","result":"clipped","reason":"rampe","value":26.5}'
```

Publier une alerte comme le fera l'edge :

```bash
docker exec orca-mosquitto mosquitto_pub -q 1 -t orca/parc-nice/a1/alert/critique \
  -m '{"type":"threshold","subject":"temperature_c","timestamp":"2026-12-01T13:20:00Z"}'
```

## Lancement

Avec Docker, depuis la racine du dépôt (le service attend la migration de la base) :

```bash
docker compose up -d --build
curl http://localhost:8000/tanks
```

En local, avec le broker et la base de `compose.yml` déjà lancés :

```bash
cd fog
python -m venv .venv && .venv/bin/pip install -e '.[dev]'   # Windows : .venv\Scripts\pip
ORCA_FOG_TANKS_FILE=../config/tanks.yaml \
  ORCA_FOG_REPORT_SCHEMA_FILE=../docs/contracts/rapport-de-bassin.schema.json .venv/bin/orca-fog
```

Publier une mesure à la main :

```bash
docker exec orca-mosquitto mosquitto_pub -t orca/parc-nice/a1/measurement/temperature \
  -m '{"sensor":"S01","value":26.12,"unit":"°C","timestamp":"2026-12-01T13:20:00.000Z"}'
```

## Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `ORCA_FOG_MQTT_HOST` | `localhost` | Hôte du broker |
| `ORCA_FOG_MQTT_PORT` | `1883` | Port du broker |
| `ORCA_FOG_DATABASE_URL` | `postgresql://orca:orca-dev@localhost:5432/orca` | Base TimescaleDB |
| `ORCA_FOG_TANKS_FILE` | `config/tanks.yaml` | Déclaration des bassins |
| `ORCA_FOG_REPORT_SCHEMA_FILE` | `docs/contracts/rapport-de-bassin.schema.json` | JSON Schema du Rapport de bassin |
| `ORCA_FOG_HOST`, `ORCA_FOG_PORT` | `0.0.0.0`, `8000` | Écoute HTTP |
| `ORCA_FOG_LOG_LEVEL` | `info` | Niveau de journalisation |

## Développement

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

Les tests n'ont besoin ni du broker ni de la base : l'API reçoit un dépôt factice. Les tests du
dépôt contre une vraie base (`tests/test_db.py`) sont ignorés sauf si `ORCA_FOG_TEST_DATABASE_URL`
désigne une base TimescaleDB où l'utilisateur peut créer des bases ; chaque test travaille dans une
base jetable :

```bash
docker compose up -d timescaledb
ORCA_FOG_TEST_DATABASE_URL=postgresql://orca:orca-dev@localhost:5432/orca .venv/bin/pytest
```
