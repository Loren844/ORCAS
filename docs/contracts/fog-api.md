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

## WebSocket `/ws`

Version 1. Pousse à l'interface l'état de chaque bassin en temps réel : le dernier Rapport de
bassin reçu et la présence du contrôleur. En développement : `ws://localhost:5173/api/ws` (proxy
de Vite). Le serveur envoie, le client ne fait qu'écouter ; à la reconnexion, le client repart du
`snapshot`.

Chaque message est un objet JSON avec un champ `type`.

### `snapshot`

Envoyé une fois, dès la connexion : tous les bassins déclarés, triés par identifiant.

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
  ]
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

Un message de `type` inconnu est ignoré par le client : le serveur peut en ajouter (alertes,
commandes) sans casser l'interface.
