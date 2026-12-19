# Simulateur

Joue le rôle du monde physique : l'eau de chaque bassin, ses capteurs et ses actionneurs, exposés
en Modbus TCP comme du vrai matériel. Il porte aussi l'horloge simulée et l'API
d'incidents utilisée par la console de démo.

Langage : Python. Voir le [périmètre](../docs/PERIMETRE-POC.md#simulateur), la
[carte Modbus](../docs/contracts/modbus-map.md) et le [modèle physique](../model/README.md).

## Ce qui est simulé

Les bassins de `config/tanks.yaml`, chacun avec un serveur Modbus TCP sur le port
`5020 + index`, *unit id* 1 :

- **modèle physique** ([`model/`](../model/)) : température, O₂ dissous, pH, salinité,
  ammoniaque et réactif, avec l'effet réel des six actionneurs (chauffage, groupe froid,
  aérateur, pompe, injecteur pH, éclairage) ; paramètres tirés autour du profil du bassin, à
  partir d'une graine ;
- **capteurs** S01 à S19 : bruit gaussien à la moitié de la précision constructeur, chaque
  capteur à sa période (S06 toutes les 5 min, S19 toutes les heures, S08 toutes les 6 h), S02
  en °F ;
- **actionneurs** A01 à A06 : un *coil* chacun ; au démarrage, la pompe et l'aérateur tournent ;
  A05 est une impulsion (une écriture à 1 injecte une dose, puis le *coil* revient à 0) ;
- **mesure à la demande** : le *coil* 6 déclenche une mesure de S08 (ammoniaque) ;
- **horloge simulée** publiée sur `orca/sim/clock` (*retained*) quand un broker est indiqué, et
  pour chaque bassin sur `orca/sim/clock/{tank}`, que son contrôleur écoute.

## API d'incidents (issue #16)

Sur le port 8100 ([contrat](../docs/contracts/chaos-api.md), OpenAPI sur
http://localhost:8100/docs) : perturbation d'une grandeur (y compris la température du local),
défauts de capteurs (dérive, valeur figée, sonde muette, sentinelle), pannes d'actionneurs
(organe HS, pompe désamorcée), défaut d'horloge d'un bassin, coupure réseau d'un contrôleur
(`docker network disconnect`, voir [l'ADR](../docs/adr/coupure-reseau-par-le-reseau-docker.md)),
nourrissage, facteur de temps, et journal horodaté des injections.

```bash
curl -X POST localhost:8100/tanks/a1/faults -H 'Content-Type: application/json' \
  -d '{"device": "S03", "type": "mute"}'                         # INC-03
curl -X DELETE localhost:8100/tanks/a1/faults/S03                # retrait
curl -X POST localhost:8100/tanks/a1/perturb -H 'Content-Type: application/json' \
  -d '{"quantity": "room_c", "offset": 8}'                        # INC-08
curl -X POST localhost:8100/tanks/b1/network -H 'Content-Type: application/json' \
  -d '{"connected": false}'                                       # INC-07
curl -X PUT localhost:8100/clock -H 'Content-Type: application/json' -d '{"factor": 60}'
curl localhost:8100/injections
```

## Développement

```bash
python3 -m venv .venv
.venv/bin/pip install -e ../model -e ".[dev]"
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest
```

Le test de publication de l'horloge démarre un `mosquitto` local, et est ignoré s'il est absent.

## Lancer

Depuis la racine du dépôt :

```bash
simulator/.venv/bin/orca-simulator --time-factor 600 --mqtt-host 127.0.0.1
```

Avec Docker (image construite depuis la racine, pour embarquer `model/`) :

```bash
docker build -f simulator/Dockerfile -t orca-simulator .
docker run --rm -v "$PWD/config:/config:ro" -e ORCA_SIM_TANKS_FILE=/config/tanks.yaml \
  -p 5020-5025:5020-5025 orca-simulator --time-factor 600
```

| Option | Variable | Défaut | Rôle |
|---|---|---|---|
| `--tanks-file` | `ORCA_SIM_TANKS_FILE` | `config/tanks.yaml` | Bassins à simuler |
| `--tank` | `ORCA_SIM_TANK` | tous | Ne simuler que ces bassins (`a1,b2`) |
| `--host` | `ORCA_SIM_HOST` | `0.0.0.0` | Adresse d'écoute Modbus |
| `--base-port` | `ORCA_SIM_BASE_PORT` | `5020` | Port Modbus du bassin d'index 0 |
| `--step` | `ORCA_SIM_STEP_S` | `1.0` | Pas réel de la boucle, en s |
| `--time-factor` | `ORCA_SIM_TIME_FACTOR` | `1` | Facteur de l'horloge simulée (×1 à ×600) |
| `--sim-start` | `ORCA_SIM_SIM_START` | maintenant | Temps simulé au démarrage (ISO 8601) |
| `--seed` | `ORCA_SIM_SEED` | `orca` | Graine des paramètres des bassins et du bruit |
| `--mqtt-host` | `ORCA_SIM_MQTT_HOST` | aucun | Broker où publier l'horloge |
| `--mqtt-port` | `ORCA_SIM_MQTT_PORT` | `1883` | Port du broker |
| `--api-port` | `ORCA_SIM_API_PORT` | `8100` | Port de l'API d'incidents (0 : pas d'API) |
| `--site-network` | `ORCA_SIM_SITE_NETWORK` | `orca_net` | Réseau dont la coupure déconnecte un edge |
| `--log-level` | `ORCA_SIM_LOG_LEVEL` | `INFO` | Niveau de journalisation |

Paramètres de bassin reconnus sous `simulator:` dans `config/tanks.yaml` : `volume_l`,
`room_temp_c`, `initial_temp_c`, `initial_reagent_pct`, et tout paramètre physique de
`orca_model.tank.TankParams` (`tau_h`, `heater_power_w`…), qui est alors fixé sans tirage.

## Essayer

Avec le simulateur lancé à ×600, couper l'aérateur du bassin `a1` et suivre son O₂ (moyenne
des sondes S04 et S05) :

```python
import time
from pymodbus.client import ModbusTcpClient

client = ModbusTcpClient("127.0.0.1", port=5020)  # a1, premier bassin
client.connect()
o2 = lambda: sum(client.read_input_registers(3, count=2, device_id=1).registers) / 200
print("aérateur ON ", o2(), "mg/L")
client.write_coil(2, False, device_id=1)  # A03 aérateur
for _ in range(6):
    time.sleep(5)
    print("aérateur OFF", o2(), "mg/L")
```

Le simulateur affiche aussi l'état vrai de chaque bassin toutes les 30 s.
