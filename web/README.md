# Interface web

Une application, plusieurs pages : vue parc, vue bassin (avec vue 3D), historique, configuration
des seuils et console d'incidents. Elle passe par l'API du serveur de parc, sauf la console qui
appelle l'API du simulateur.

Langage : TypeScript / React. Voir le [périmètre](../docs/PERIMETRE-POC.md#62-interface-web).

## v0 (issue #5)

Routes : `/` (parc), `/bassins/:tankId` (bassin), `/historique`, `/console`. Seule la page parc
est remplie : la dernière température de chaque bassin, rafraîchie toutes les 5 s.

## Lancement

Le serveur de parc doit tourner (`docker compose up -d --build` à la racine du dépôt).

```bash
cd web
npm install
npm run dev          # http://localhost:5173
```

Le serveur de développement relaie `/api/*` vers le fog (`http://localhost:8000` par défaut,
`ORCA_FOG_URL` pour changer). Le navigateur ne voit qu'une origine : pas de CORS à configurer.

## Vérifications

```bash
npm run lint
npm run build        # vérifie aussi les types TypeScript
```
