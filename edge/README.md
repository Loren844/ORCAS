# Contrôleur de bassin (edge)

Un processus par bassin. Tout ce qui est nécessaire à la survie du bassin est calculé ici, sans
dépendance au réseau : acquisition Modbus, prétraitement, fusion, *digital twin*, qualification,
décision, régulation sous garde-fous, tampon local et publication du Rapport de bassin.

Langage : Rust. Voir le [périmètre](../docs/PERIMETRE-POC.md#5-edge-rust-un-conteneur-par-bassin).

## État

Acquisition, prétraitement et qualification (issue #7) :

- **P2** : chaque capteur de la [carte Modbus](../docs/contracts/modbus-map.md) est lu à sa période
  propre, **en temps simulé** : 60 s pour T, pH, O₂, débit et puissance, 5 min pour la salinité,
  1 h pour le réactif. L'ammoniaque S08 est adaptative : 6 h en nominal, une lecture 2 h après
  chaque nourrissage déclaré, et toutes les heures tant que la dernière valeur dépasse
  `ORCA_EDGE_NH3_WATCH_MG_L` ;
- **ACL** : échelles, °F → °C, sentinelles (`0xFFFF`, et zéro exact pour T et pH), plage de mesure
  du capteur ;
- **P3, P4** : médian sur 5 points puis moyenne glissante sur 5 points. Une valeur INVALIDE
  n'entre pas dans les filtres ;
- **P5** : horodatage en temps simulé, d'après la dernière référence `orca/sim/clock/{tank}` (horloge du bassin) extrapolée
  par une horloge monotone. Avant la première référence, les mesures sont `SUSPECTE` (« horloge
  non synchronisée ») ; un horodatage qui recule est rejeté ;
- **P6a** : fusion des sondes de température (S01, S02) et d'O₂ (S04, S05) par l'inverse de la
  variance ; au-delà de 3σ d'écart, les deux sondes passent `SUSPECTE` sans coupable désigné ;
- **P7** : les 10 règles ordonnées du rapport data (§5.1) et la détection de valeur figée, avec
  motif. Les règles 5 (maintenance), 6 (étalonnage) et 9 (modèle local) sont prêtes mais pas
  encore alimentées : elles le seront par la configuration (#12) et le modèle local (#18).

Code : `acl.rs`, `schedule.rs`, `filter.rs`, `clock.rs`, `fusion.rs`, `quality.rs`, assemblés et
testables sans réseau dans `pipeline.rs`.

Agrégation et publication (issue #8) :

- **P9** : fenêtres de 5 minutes simulées, alignées sur les multiples de 5 minutes. Par grandeur :
  moyenne, min, max, écart-type, échantillons retenus (`n_valid`, VALIDE) et rejetés, qualité et
  motif. Une grandeur sans mesure dans la fenêtre (ammoniaque, réactif) est omise ;
- **Rapport de bassin** ([schéma](../docs/contracts/rapport-de-bassin.schema.json)) publié à la
  fin de chaque fenêtre sur `orca/{site}/{tank}/report`, QoS 0. C'est le seul *topic* de données
  du contrôleur. `identity.seq` est un compteur persisté en SQLite (incrémenté avant l'envoi,
  il survit au redémarrage) et `identity.boot_id` un UUID tiré à chaque démarrage. Les blocs
  `state` (NOMINAL, `degraded` si une grandeur vitale n'est pas VALIDE), `local_model` et
  `commands` restent minimaux jusqu'à #12, #18 et #13 ;
- **présence** : `{"online": true}` sur `orca/{site}/{tank}/presence` (QoS 1, *retained*) à chaque
  connexion ; *Last Will* `{"online": false}`, publié aussi à l'arrêt propre.

Code : `aggregate.rs`, `report.rs`, `store.rs`.

Le contrôleur ne s'arrête pas sur une panne : la connexion Modbus est rouverte au tour suivant, le
client MQTT se reconnecte seul et une publication impossible est abandonnée sans bloquer
l'acquisition.

## Développement

```bash
cargo fmt --check && cargo clippy --all-targets
cargo test
```

## Lancer

Contre le [simulateur](../simulator/README.md) et un broker MQTT locaux (à ×600, un rapport
toutes les 0,5 s) :

```bash
mosquitto -p 1883
../simulator/.venv/bin/orca-simulator --tank a1 --time-factor 600 --mqtt-host 127.0.0.1
ORCA_EDGE_SITE=parc-nice ORCA_EDGE_TANK=a1 cargo run
mosquitto_sub -t 'orca/parc-nice/a1/#' -v
```

La base locale est créée dans `./data` (`ORCA_EDGE_DATA_DIR`).

Ou avec Docker (le simulateur et le broker joignables sous les noms `simulator` et `mosquitto`) :

```bash
docker build -t orca-edge .
docker run --rm -e ORCA_EDGE_SITE=brest -e ORCA_EDGE_TANK=b01 \
  -e ORCA_EDGE_MODBUS_HOST=simulator -e ORCA_EDGE_MQTT_HOST=mosquitto \
  -v orca-edge-b01:/var/lib/orca-edge orca-edge
```

Le volume conserve le compteur des rapports d'un redémarrage à l'autre ; `scripts/gen_compose.py`
en déclare un par bassin.

| Variable | Défaut | Rôle |
|---|---|---|
| `ORCA_EDGE_SITE` | obligatoire | Identifiant du site (segment de topic) |
| `ORCA_EDGE_TANK` | obligatoire | Identifiant du bassin (segment de topic) |
| `ORCA_EDGE_MODBUS_HOST` | `127.0.0.1` | Serveur Modbus TCP du bassin |
| `ORCA_EDGE_MODBUS_PORT` | `5020` | Port Modbus (`5020 + index du bassin`) |
| `ORCA_EDGE_MODBUS_UNIT_ID` | `1` | *Unit id* Modbus |
| `ORCA_EDGE_MODBUS_TIMEOUT_S` | `5` | Délai maximal d'une connexion ou d'une lecture, en s |
| `ORCA_EDGE_MQTT_HOST` | `127.0.0.1` | Broker MQTT |
| `ORCA_EDGE_MQTT_PORT` | `1883` | Port du broker |
| `ORCA_EDGE_TICK_S` | `0.05` | Pas réel de la boucle d'acquisition, en s ; doit rester sous 60 s / facteur de l'horloge |
| `ORCA_EDGE_NH3_WATCH_MG_L` | aucun | Seuil de surveillance de l'ammoniaque (provisoire, en attendant #12) |
| `ORCA_EDGE_DATA_DIR` | `data` (`/var/lib/orca-edge` dans l'image) | Dossier de la base SQLite locale |
| `ORCA_EDGE_LOG_LEVEL` | `info` | Filtre de journalisation (`debug`, `orca_edge=debug`…) |
