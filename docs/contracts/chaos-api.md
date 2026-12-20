# API d'incidents (simulateur)

API HTTP du simulateur, appelée par la console d'incidents. Port 8100, publié sur l'hôte local
seulement. Documentation OpenAPI générée : http://localhost:8100/docs.

Version 2.

Chaque injection et chaque retrait est noté dans le journal (`GET /injections`). Les réponses des
routes d'un bassin renvoient l'état du bassin après l'opération (format de `GET /tanks/{tank}`).

| Méthode | Chemin | Effet |
|---|---|---|
| `GET` | `/tanks` | État de tous les bassins |
| `GET` | `/tanks/{tank}` | État d'un bassin |
| `POST` | `/tanks/{tank}/perturb` | Fixe ou décale une grandeur physique |
| `POST` | `/tanks/{tank}/faults` | Défaut de capteur, d'actionneur ou d'horloge |
| `DELETE` | `/tanks/{tank}/faults/{device}` | Retire un défaut |
| `POST` | `/tanks/{tank}/network` | Coupe ou rétablit la liaison réseau du contrôleur (INC-07) |
| `POST` | `/tanks/{tank}/feeding` | Nourrissage déclaré : pic d'ammoniaque 2 à 3 h après |
| `GET` | `/clock` | Horloge simulée |
| `PUT` | `/clock` | `{"factor": 60}` : facteur d'accélération du temps (1 à 600) |
| `GET` | `/injections` | Journal horodaté des injections (calcul des délais K01, K02) |

À venir : `POST /scenarios/{id}` (catalogue INC-01 … INC-12, #25) et `POST|DELETE
/tanks/{tank}/replay` (une grandeur suit une série réelle, #33).

## État d'un bassin

```json
{
  "id": "a1",
  "profile": "A",
  "state": {
    "temperature_c": 26.01, "room_c": 22.0, "o2_mg_l": 6.79, "ph": 8.2,
    "salinity_ppt": 35.0, "nh3_mg_l": 0.005, "reagent_pct": 80.0,
    "food_mg_l": 0.0, "pump_primed": true
  },
  "actuators": { "A01": false, "A02": false, "A03": true, "A04": true, "A05": false, "A06": false },
  "faults": { "S04": { "type": "drift", "rate": -0.5 }, "clock": { "type": "silent" } },
  "network_connected": true
}
```

`state` est l'état physique **vrai** (ce que les capteurs mesureraient sans bruit ni défaut) ;
`actuators`, l'état des *coils* tel que le contrôleur les a écrits.

## `POST /tanks/{tank}/perturb`

```json
{ "quantity": "room_c", "offset": 8 }
```

`quantity` : `temperature_c`, `room_c` (température du local, INC-08), `o2_mg_l`, `ph`,
`salinity_ppt`, `nh3_mg_l`, `reagent_pct` (INC-09). Préciser `set` (nouvelle valeur) **ou**
`offset` (décalage). La valeur est bornée à la plage physique de la grandeur. La perturbation
s'applique une fois : le modèle fait ensuite évoluer la grandeur normalement.

## `POST /tanks/{tank}/faults`

```json
{ "device": "S04", "type": "drift", "rate": -0.5 }
```

| `device` | `type` | Effet |
|---|---|---|
| Capteur `S01`…`S19` | `drift` | Biais qui croît de `rate` (unité de la grandeur) par heure simulée (INC-02) |
| | `stuck` | Valeur brute figée à celle du moment de l'injection (INC-04) |
| | `mute` | Exception Modbus `0x0B` à chaque lecture du registre (INC-03) |
| | `sentinel` | Registre à `0xFFFF` (INC-05) |
| Actionneur `A01`…`A06` | `broken` | Le *coil* garde la valeur écrite, mais l'organe ne fait rien et ne consomme rien (INC-01 pour A01) |
| `A04` | `unprimed` | Pompe désamorcée : elle consomme, mais le débit est nul et l'eau ne circule plus (INC-06) |
| `clock` | `offset` | L'horloge du bassin (`orca/sim/clock/{tank}`) est décalée de `offset_s` secondes simulées |
| | `silent` | L'horloge du bassin n'est plus publiée et son message *retained* est effacé : le contrôleur garde sa dernière référence (et dérive au prochain changement de facteur) ; redémarré, il n'en reçoit aucune |

Un nouveau défaut sur un équipement remplace le précédent. `404` : bassin ou équipement inconnu ;
`422` : défaut qui ne s'applique pas à cet équipement.

## `DELETE /tanks/{tank}/faults/{device}`

Retire le défaut : le capteur mesure de nouveau la valeur vraie, l'organe fonctionne, la pompe est
réamorcée, l'horloge est republiée juste. `404` s'il n'y avait pas de défaut.

## `POST /tanks/{tank}/network`

`{"connected": false}` : `docker network disconnect orca_net orca-edge-{tank}`. Le contrôleur
garde le bus de terrain (`field_net`), donc ses capteurs et sa régulation. `{"connected": true}`
le reconnecte. Sans effet si l'état demandé est déjà le bon. `503` : démon Docker injoignable.
Voir [l'ADR](../adr/coupure-reseau-par-le-reseau-docker.md).

## `POST /tanks/{tank}/feeding`

Corps facultatif `{"amount_mg_l": 0.06}` : ammoniaque libérée au total par le repas (repas
standard par défaut). La nourriture se décompose en quelques heures ; avec le filtre biologique,
le pic d'ammoniaque arrive 2 à 3 h après le repas, au-dessus du seuil d'alerte du profil A. La
période de S08 étant de 6 h, seule une mesure déclenchée par le contrôleur (*coil* 6 de la
[carte Modbus](modbus-map.md)) le voit à temps.

## `GET /clock`, `PUT /clock`

```json
{ "factor": 60, "sim_now": "2026-12-01T13:20:00Z", "real_epoch": 1765000000.0, "sim_epoch": 1764595200.0 }
```

Changer le facteur publie une nouvelle référence d'horloge (`orca/sim/clock` et l'horloge de
chaque bassin), prise à l'instant du changement : le temps simulé reste continu.

## `GET /injections`

```json
[
  {
    "id": 1,
    "real_time": "2026-12-15T17:23:19.490Z",
    "sim_time": "2026-12-01T13:20:00.000Z",
    "tank": "a1",
    "action": "fault",
    "detail": { "device": "S03", "type": "mute" }
  }
]
```

`action` : `perturb`, `fault`, `fault_cleared`, `network`, `feeding`, `clock_factor` (`tank` à
`null`). Le délai de détection d'un incident (K01) est l'écart entre `sim_time` et l'horodatage de
l'alerte qu'il provoque.
