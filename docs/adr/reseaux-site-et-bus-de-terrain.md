# Deux réseaux Docker, un simulateur par bassin

- Statut : acceptée (simplification du POC)
- Date : 2026-12-01
- Contexte : issue #4

## Contexte

Le rapport d'architecture (§7.7) sépare le bus de terrain, isolé, du réseau de site, et le rapport
Data (§7) prévoit un segment RS-485 par bassin : une coupure de câble ne doit toucher qu'un bassin.
L'incident INC-07 coupe la liaison réseau d'un contrôleur par `docker network disconnect` : le
bassin passe `HORS LIGNE` mais continue de réguler.

Le simulateur v0 est un processus mono-bassin ; l'index du bassin fixe son port Modbus
(`5020 + index`, `docs/contracts/modbus-map.md`).

## Décision

- `orca_net` : réseau de site (broker, base, fog, interface, contrôleurs).
- `field_net` : bus de terrain (simulateurs et contrôleurs), `internal: true`, donc sans accès
  depuis l'hôte ni vers l'extérieur.
- Chaque contrôleur est sur les deux réseaux. INC-07 le déconnecte de `orca_net` seulement : il
  garde son capteur.
- Noms de réseaux et de conteneurs fixes (`orca_net`, `field_net`, `orca-edge-<id>`).
- `scripts/gen_compose.py` génère un simulateur et un contrôleur par bassin. Chaque simulateur
  écoute sur le port Modbus de son bassin (`5020 + index`), comme le fera le simulateur
  multi-bassins.

## Alternatives écartées

- **Un réseau `field_net` par bassin** : fidèle au rapport, mais une déclaration de réseau de plus
  par bassin pour un isolement que les contrôleurs respectent déjà (chacun ne cible que son
  simulateur).
- **Un seul réseau** : INC-07 couperait aussi le bus de terrain, et le contrôleur perdrait ses
  capteurs.

## Conséquences

- Un contrôleur peut techniquement joindre le simulateur d'un autre bassin. Aucun code ne le
  fait.
- Quand le simulateur devient un service unique pour tous les bassins, seul `gen_compose.py`
  change : le port et le nom de service des contrôleurs ne bougent pas.
- Le simulateur ne rejoint pas `orca_net` en S1 ; il devra le faire pour publier
  `orca/sim/clock` et servir l'API d'incidents.
- L'hôte n'atteint pas le Modbus des simulateurs ; pour un test manuel, lancer un client dans un
  conteneur rattaché à `field_net`.
