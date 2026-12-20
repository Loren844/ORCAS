# Topics MQTT

Version 2 : `issued_at` et `ttl` dans les commandes, format des alertes et des acquittements.

Hiérarchie `orca/{site}/{tank}/…` (rapport d'architecture §6.4). Charges utiles en JSON, horodatages
en temps simulé, ISO 8601 UTC.

| *Topic* | Sens | QoS | *Retained* | Flux | Contenu |
|---|---|---|---|---|---|
| `orca/{site}/{tank}/report` | edge → fog | 0 | non | F1 | Rapport de bassin complet ([schéma](rapport-de-bassin.schema.json)), toutes les 5 min simulées |
| `orca/{site}/{tank}/presence` | edge → fog | 1 | **oui** | F8 | `{"online": true}` ; *Last Will* `{"online": false}` |
| `orca/{site}/{tank}/alert/{severity}` | edge → fog | 1 | non | F2 | Alerte locale (`critique`, `majeure`, `information`), [format](#alertes-f2) |
| `orca/{site}/{tank}/command/{actuator}` | fog → edge | 2 | non | F3 | `{"id", "mode", "value", "requested_by", "issued_at", "ttl"}`, [format](#commandes-f3) |
| `orca/{site}/{tank}/command/{actuator}/ack` | edge → fog | 2 | non | F3 | `{"id", "result": "accepted\|clipped\|refused", "reason", "value"}` |
| `orca/{site}/{tank}/config` | fog → edge | 1 | **oui** | F4 | Configuration versionnée (seuils, paramètres du modèle local) |
| `orca/{site}/{tank}/maintenance` | fog → edge | 1 | **oui** | F13 | Équipements déclarés en maintenance |
| `orca/sim/clock` | simulator → fog, web | 1 | **oui** | — | `{"real_epoch", "sim_epoch", "factor"}` |
| `orca/sim/clock/{tank}` | simulator → edge | 1 | **oui** | — | Même référence, pour le seul contrôleur du bassin ; décalée ou effacée (charge vide) par un défaut d'horloge de l'API d'incidents |

Un seul *topic* de données : `report`. Les extraits `status` et `measurement/{quantity}` ne sont pas
publiés, pour qu'aucune copie partielle ne se désynchronise du rapport. `presence` et `alert`
restent à part : ce sont des événements, pas des copies du rapport.

Le rapport porte `identity.seq`, compteur monotone persisté par le contrôleur (deux rapports
successifs d'un bassin ont des `seq` consécutifs, y compris après un redémarrage), et
`identity.boot_id`, tiré à chaque démarrage. Un trou dans les `seq` signale un rapport perdu.

## Alertes (F2)

Le contrôleur publie une alerte quand une cause apparaît, puis à nouveau quand elle disparaît
(`"active": false`). La criticité est le dernier segment du *topic*.

```json
{
  "type": "threshold",
  "subject": "temperature_c",
  "active": true,
  "timestamp": "2026-12-01T13:20:00.000Z",
  "message": "Température haute : 29,4 °C (critique ≥ 29,0)",
  "detail": { "value": 29.4, "threshold": 29.0 }
}
```

| Champ | Obligatoire | Contenu |
|---|---|---|
| `type` | oui | Nature de la cause : `threshold`, `actuator`, `reagent`… |
| `subject` | non | Ce sur quoi porte la cause : grandeur (`temperature_c`) ou équipement (`A01`) |
| `active` | non, `true` par défaut | `false` : la cause a disparu (retour à la normale, hystérésis franchie) |
| `timestamp` | oui | Détection, ISO 8601 UTC, temps simulé |
| `message` | non | Texte lisible par l'opérateur |
| `detail` | non | Objet libre (valeur, seuil…) |

La **cause** d'une alerte est `type` ou `type:subject`. Le serveur de parc n'ouvre qu'une alerte par
cause et par bassin tant qu'elle n'est pas close : une nouvelle détection de la même cause met
l'alerte à jour (anti-répétition, EX-A06). Le contrôleur confirme lui-même la détection (3 mesures,
2 pour le critique) avant de publier.

## Commandes (F3)

Commande publiée par le serveur de parc sur `command/{actuator}`, `actuator` de `A01` à `A06`
([carte Modbus](modbus-map.md)) :

```json
{
  "id": "6f1c2a7e-3b0d-4e55-9a8c-1d2e3f405162",
  "mode": "MANUEL",
  "value": 27.0,
  "requested_by": "technicien",
  "issued_at": "2026-12-01T13:20:00.000Z",
  "ttl": 300
}
```

| Champ | Contenu |
|---|---|
| `id` | Identifiant de corrélation, unique (UUID) |
| `mode` | `MANUEL` : l'opérateur impose `value` ; `AUTO` : rend l'actionneur à la régulation, `value` à `null` |
| `value` | Booléen (marche / arrêt), nombre (consigne) ou `null` |
| `requested_by` | Opérateur à l'origine de la commande |
| `issued_at` | Émission par le serveur de parc, ISO 8601 UTC, temps simulé |
| `ttl` | Durée de validité en secondes de temps simulé, à partir de `issued_at` |

Le contrôleur répond sur `command/{actuator}/ack` :

```json
{ "id": "6f1c2a7e-3b0d-4e55-9a8c-1d2e3f405162", "result": "clipped", "reason": "rampe ΔT ≤ 0,5 °C/h", "value": 26.5 }
```

| Champ | Contenu |
|---|---|
| `id` | Celui de la commande |
| `result` | `accepted`, `clipped` (appliquée en partie, garde-fou) ou `refused` |
| `reason` | Motif, obligatoire pour `clipped` et `refused` |
| `value` | Valeur réellement appliquée, facultative |

Anti-rejeu : le contrôleur refuse (`refused`) une commande reçue après `issued_at + ttl`
(motif `expired`, selon son horloge simulée) ou dont l'`id` a déjà été traité (motif `duplicate`).
Une commande rejouée par le broker n'est donc jamais exécutée deux fois. Sans réponse avant
`issued_at + ttl`, le serveur de parc considère la commande expirée.

## Clés d'idempotence

Le tampon de l'*edge* rejoue en « au moins une fois » ; le serveur de parc écrit en
`INSERT … ON CONFLICT DO NOTHING` sur :

| Message | Clé |
|---|---|
| Rapport de bassin | `(tank, window_start)` |
| Alerte, événement | `(tank, cause, timestamp)` |
| Commande | `id` (identifiant de corrélation) |

## Rejeu après coupure

Ordre : alertes, puis changements d'état, puis rapports ; chronologique à criticité égale ; débit
limité pour ne pas pénaliser les bassins restés en ligne.
