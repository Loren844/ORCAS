# TimescaleDB pour les séries temporelles et le relationnel

- Statut : acceptée
- Date : 2026-12-01
- Contexte : issue #4

## Contexte

Le serveur de parc stocke deux familles de données (rapport d'architecture, §7.6) :

- des **séries temporelles** : agrégats et rapports de bassin, écrits en continu, interrogés par
  période, avec une rétention de 90 jours ;
- du **relationnel** : configurations, alertes, commandes, bassins, qui portent des invariants
  (I1 à I4) exigeant des transactions.

Le rapport écarte une base unique *d'une seule nature* : une base relationnelle seule n'offre ni
rétention ni sous-échantillonnage natifs, une base de séries seule ne porte pas les invariants.

## Décision

Une instance [TimescaleDB](https://www.timescale.com/) (PostgreSQL 16 et son extension) héberge
les deux familles, séparées au niveau des tables :

- **hypertables** : `measurement`, `tank_report`, `measurement_agg` ;
- **tables relationnelles** : `profile`, `tank`, `tank_config`, `alert_event`, `command`.

La rétention de 90 jours est une politique native (`add_retention_policy`).

Le schéma est dans `fog/migrations/*.sql`, appliqué dans l'ordre par le service ponctuel
`db-migrate` de `compose.yml` (`scripts/migrate.sh`). Chaque migration est transactionnelle et
enregistrée dans `schema_migration` : relancer `docker compose up` n'applique que les nouvelles.
Les services qui utilisent la base attendent `db-migrate` avec
`condition: service_completed_successfully`.

## Alternatives écartées

- **PostgreSQL seul** : pas de rétention ni de partitionnement temporel natifs.
- **InfluxDB et PostgreSQL** : respecte à la lettre les deux familles du rapport, mais deux
  moteurs à exploiter et à sauvegarder pour 6 bassins.
- **Migrations par `/docker-entrypoint-initdb.d`** : ne s'exécutent que sur un volume vide, donc
  toute migration suivante imposerait de détruire la base.

## Conséquences

- Le rapport distingue deux familles de stockage ; le POC les met dans un même moteur. La
  séparation par nature de donnée reste visible dans le schéma, et peut devenir une séparation
  physique sans changer les tables.
- Pas de clé étrangère depuis les hypertables vers `tank` : une mesure d'un bassin encore
  inconnu est conservée.
- `measurement` (mesure brute du contrôleur v0) est provisoire : elle disparaît quand le
  contrôleur publie des agrégats.
- L'image est référencée en `latest-pg16` : à figer sur une version précise avant la démo.
