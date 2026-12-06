# API du serveur de parc

Version 0. REST + JSON, servie par le fog sur le port 8000. La documentation OpenAPI générée est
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
