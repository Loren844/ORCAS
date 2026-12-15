# Interface web

Une application, plusieurs pages : vue parc, vue bassin (avec vue 3D), historique, configuration
des seuils et console d'incidents. Elle passe par l'API du serveur de parc, sauf la console qui
appelle l'API du simulateur.

Langage : TypeScript / React. Voir le [périmètre](../docs/PERIMETRE-POC.md#62-interface-web).

## Pages

Routes : `/` (parc), `/bassins/:tankId` (bassin), `/historique`, `/console`.

- **Parc** (issue #10) : une carte par bassin avec son état (couleur et libellé), la présence du
  contrôleur, la couverture dégradée et les grandeurs clés (température, pH, O₂, salinité) ; une
  grandeur non valide porte sa qualité.
- **Bassin** (issue #10) : toutes les grandeurs du dernier Rapport de bassin, avec moyenne,
  min – max, écart-type, échantillons, qualité et motif ; les équipements en défaut. Une valeur
  absente ou `INVALIDE` reste affichée comme « Valeur manquante », avec son motif (EX-D08).

Les deux pages sont mises à jour en temps réel par le WebSocket `/ws` du serveur de parc
([contrat](../docs/contracts/fog-api.md#websocket-ws)), via `src/realtime.ts` : une seule connexion
pour toute l'application, reconnectée automatiquement ; l'indicateur en haut à droite en donne
l'état.

## Lancement

Le serveur de parc doit tourner (`docker compose up -d --build` à la racine du dépôt) et servir
`/ws` (issue #9).

```bash
cd web
npm install
npm run dev          # http://localhost:5173
```

Le serveur de développement relaie `/api/*` (WebSocket compris) vers le fog
(`http://localhost:8000` par défaut, `ORCA_FOG_URL` pour changer). Le navigateur ne voit qu'une
origine : pas de CORS à configurer.

### Sans le fog : faux serveur de parc

`scripts/mock-fog.mjs` sert le WebSocket du contrat sur le port 8001 avec les bassins de
`config/tanks.yaml` et des scénarios joués en boucle (mesure `SUSPECTE`, sonde muette, bassin hors
ligne, dérive jusqu'en alerte…). Dans deux terminaux :

```bash
npm run mock         # faux fog sur ws://localhost:8001/ws
npm run dev:mock     # interface reliée au faux fog, http://localhost:5173
```

## Vérifications

```bash
npm run lint
npm run build        # vérifie aussi les types TypeScript
```
