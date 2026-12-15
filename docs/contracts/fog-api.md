# API du serveur de parc

REST + JSON et WebSocket, servis par le fog sur le port 8000. La documentation OpenAPI générée est
sur `/docs`. En développement, l'interface web l'appelle sous `/api/…` (proxy de Vite).

## `GET /tanks`

Bassins déclarés dans `config/tanks.yaml`, triés par identifiant, avec la dernière mesure de
chaque grandeur. Un bassin qui n'a encore rien publié a un objet `measurements` vide.

```json
[
  {
    "id": "a1",
    "label": "Récif 1",
    "profile": "A",
    "measurements": {
      "temperature": {
        "value": 26.12,
        "unit": "°C",
        "sensor": "S01",
        "timestamp": "2026-12-01T13:20:00Z"
      }
    }
  }
]
```

| Champ | Type | Contenu |
|---|---|---|
| `id` | chaîne | Identifiant du bassin |
| `label` | chaîne ou `null` | Nom affiché |
| `profile` | chaîne | Profil `A`, `B` ou `C` |
| `measurements` | objet | Clé = grandeur (dernier segment du topic de mesure) |
| `measurements.*.value` | nombre ou `null` | `null` : capteur en défaut |
| `measurements.*.unit` | chaîne | Unité du domaine |
| `measurements.*.sensor` | chaîne | Capteur source (`S01`…) |
| `measurements.*.timestamp` | chaîne | Horodatage de la mesure, ISO 8601 UTC, temps simulé |

## `GET /health`

`{"status": "ok"}` tant que le processus répond.

## Alertes

Une alerte correspond à une **cause** sur un bassin (`presence`, `quality:ph`,
`threshold:temperature_c`…) : tant qu'elle n'est pas close, une cause n'a qu'une alerte, que les
nouvelles détections mettent à jour (anti-répétition, EX-A06). Cycle de vie :
`OUVERTE` → `ACQUITTEE` → `CLOSE`. Une alerte se ferme quand sa cause a disparu (`active: false`)
**et** qu'elle a été acquittée, dans n'importe quel ordre.

Sources :

| Cause | Source | Criticité | Ouverture |
|---|---|---|---|
| Reçue sur `alert/{severity}` : `type` ou `type:subject` | `edge` | Celle du *topic* | Dès réception (l'edge a confirmé) |
| `quality:{grandeur}` : qualité de l'agrégat du rapport | `fog` | `majeure` (`INVALIDE`), `information` (`SUSPECTE`) | 2 rapports consécutifs |
| `presence` : contrôleur `HORS LIGNE` | `fog` | `majeure` | Dès le passage hors ligne |

Une alerte active et non acquittée est ré-émise (événement `reemitted`) au plus toutes les
15 min simulées ; une aggravation est émise tout de suite (`escalated`) et annule l'acquittement.

### `GET /alerts`

Alertes, les plus récentes d'abord. Paramètres : `status` (répétable : `OUVERTE`, `ACQUITTEE`,
`CLOSE`), `tank`, `limit` (200 par défaut).

```json
[
  {
    "id": "0b5d0d8e-3f0a-4a5e-9a51-6f0d0f6d2a11",
    "tank": "a1",
    "cause": "threshold:temperature_c",
    "source": "edge",
    "severity": "critique",
    "status": "OUVERTE",
    "active": true,
    "message": "Température haute : 29,4 °C (critique ≥ 29,0)",
    "detail": { "value": 29.4, "threshold": 29.0 },
    "opened_at": "2026-12-01T13:20:00.000Z",
    "last_seen_at": "2026-12-01T13:25:00.000Z",
    "last_emitted_at": "2026-12-01T13:20:00.000Z",
    "occurrences": 2,
    "resolved_at": null,
    "acknowledged_at": null,
    "acknowledged_by": null,
    "closed_at": null
  }
]
```

| Champ | Contenu |
|---|---|
| `active` | `false` : la cause a disparu (`resolved_at`), l'alerte attend son acquittement |
| `occurrences` | Détections de la cause depuis l'ouverture |
| `last_emitted_at` | Dernière émission (ouverture, aggravation, ré-émission) |

Horodatages en temps simulé, ISO 8601 UTC.

### `POST /alerts/{id}/ack`

Corps `{"by": "technicien"}`. Renvoie l'alerte, `ACQUITTEE`, ou `CLOSE` si sa cause avait déjà
disparu. Acquitter une alerte déjà acquittée est sans effet. `404` : alerte inconnue ou déjà close.

## Commandes

### `POST /tanks/{tank}/commands`

```json
{ "actuator": "A01", "mode": "MANUEL", "value": 27.0, "requested_by": "technicien", "ttl": 300 }
```

| Champ | Contenu |
|---|---|
| `actuator` | `A01` à `A06` ([carte Modbus](modbus-map.md)) |
| `mode` | `MANUEL` (avec `value`) ou `AUTO` (rend l'actionneur à la régulation, `value` à `null`) |
| `value` | Booléen (marche / arrêt) ou nombre (consigne) |
| `ttl` | Facultatif : validité en secondes de temps simulé, 300 par défaut |

Le serveur de parc attribue l'identifiant et `issued_at`, publie la commande vers l'edge
([format](mqtt-topics.md#commandes-f3)) et répond `202` avec la commande, `status: "pending"`.
`404` : bassin inconnu ; `422` : corps invalide ; `503` : broker injoignable (commande enregistrée
en `failed`). Le résultat arrive par le WebSocket (`type: command`).

```json
{
  "id": "6f1c2a7e-3b0d-4e55-9a8c-1d2e3f405162",
  "tank": "a1",
  "actuator": "A01",
  "mode": "MANUEL",
  "value": 27.0,
  "requested_by": "technicien",
  "issued_at": "2026-12-01T13:20:00.000Z",
  "ttl": 300,
  "expires_at": "2026-12-01T13:25:00.000Z",
  "status": "clipped",
  "reason": "rampe ΔT ≤ 0,5 °C/h",
  "applied_value": 26.5,
  "acked_at": "2026-12-01T13:20:01.000Z"
}
```

| `status` | Signification |
|---|---|
| `pending` | Publiée, en attente de la réponse de l'edge |
| `accepted`, `clipped`, `refused` | Réponse de l'edge ; `reason` donne le motif |
| `expired` | Aucune réponse avant `expires_at` |
| `failed` | Publication impossible |

### `GET /tanks/{tank}/commands`

Journal des commandes du bassin, les plus récentes d'abord (`limit`, 50 par défaut).

### `GET /commands/{id}`

Une commande. `404` si elle est inconnue.

## WebSocket `/ws`

Version 2 : alertes et commandes. Pousse à l'interface l'état de chaque bassin en temps réel : le dernier Rapport de
bassin reçu et la présence du contrôleur. En développement : `ws://localhost:5173/api/ws` (proxy
de Vite). Le serveur envoie, le client ne fait qu'écouter ; à la reconnexion, le client repart du
`snapshot`.

Chaque message est un objet JSON avec un champ `type`.

### `snapshot`

Envoyé une fois, dès la connexion : tous les bassins déclarés, triés par identifiant, et les
alertes non closes (format de [`GET /alerts`](#get-alerts)), les plus récentes d'abord.

```json
{
  "type": "snapshot",
  "site": "parc-nice",
  "tanks": [
    {
      "id": "a1",
      "label": "Récif 1",
      "profile": "A",
      "presence": { "online": true, "since": "2026-12-01T13:00:00Z", "reason": "online" },
      "received_at": "2026-12-01T13:20:01Z",
      "report": { "schema_version": 1, "identity": { "…": "…" } }
    }
  ],
  "alerts": [{ "id": "…", "tank": "a1", "cause": "presence", "status": "OUVERTE", "…": "…" }]
}
```

| Champ | Type | Contenu |
|---|---|---|
| `tanks[].presence` | objet ou `null` | `null` : présence encore inconnue |
| `tanks[].received_at` | chaîne ou `null` | Réception du dernier rapport, temps simulé |
| `tanks[].report` | objet ou `null` | Dernier [Rapport de bassin](rapport-de-bassin.schema.json) reçu, tel quel ; `null` si aucun |

### `report`

Un nouveau Rapport de bassin a été accepté (validé, non doublon).

```json
{ "type": "report", "tank": "a1", "received_at": "2026-12-01T13:25:01Z", "report": { "…": "…" } }
```

### `presence`

La présence d'un contrôleur a changé.

```json
{ "type": "presence", "tank": "a1", "online": false, "since": "2026-12-01T13:40:00Z", "reason": "last_will" }
```

| `reason` | Cause |
|---|---|
| `online` | `{"online": true}` reçu sur `presence` |
| `last_will` | *Last Will* `{"online": false}` reçu |
| `timeout` | 3 périodes de rapport (15 min simulées) sans rapport |

### `alert`

Une alerte a changé.

```json
{ "type": "alert", "event": "opened", "alert": { "id": "…", "status": "OUVERTE", "…": "…" } }
```

| `event` | Cause |
|---|---|
| `opened` | Nouvelle alerte |
| `escalated` | Criticité aggravée |
| `reemitted` | Toujours active, non acquittée, 15 min après la dernière émission |
| `updated` | Criticité atténuée, ou cause revenue avant l'acquittement |
| `acknowledged` | Acquittée, cause toujours active |
| `resolved` | Cause disparue, alerte pas encore acquittée |
| `closed` | Close |

`opened`, `escalated` et `reemitted` sont les émissions à notifier (#27).

### `command`

Une commande a changé de statut (publication, réponse de l'edge, expiration).

```json
{ "type": "command", "command": { "id": "…", "status": "clipped", "…": "…" } }
```

Un message de `type` inconnu est ignoré par le client : le serveur peut en ajouter sans casser
l'interface.
