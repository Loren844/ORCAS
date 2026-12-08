# Deux réseaux Docker, un simulateur commun aux bassins

- Statut : acceptée (simplification du POC)
- Date : 2026-12-01
- Contexte : issue #4

## Contexte

Le rapport d'architecture (§7.7) sépare le bus de terrain, isolé, du réseau de site, et le rapport
Data (§7) prévoit un segment RS-485 par bassin : une coupure de câble ne doit toucher qu'un bassin.
L'incident INC-07 coupe la liaison réseau d'un contrôleur par `docker network disconnect` : le
bassin passe `HORS LIGNE` mais continue de réguler.

Le simulateur est un processus unique pour tous les bassins (une horloge, un local commun pour
INC-08, une API d'incidents) ; il ouvre un serveur Modbus par bassin, sur `5020 + index`
(`docs/contracts/modbus-map.md`).

## Décision

- `orca_net` : réseau de site (broker, base, fog, interface, contrôleurs).
- `field_net` : bus de terrain (simulateur et contrôleurs), `internal: true`, donc sans accès
  depuis l'hôte ni vers l'extérieur. Le simulateur y porte un alias `sim-<id>` par bassin :
  chaque contrôleur vise « son » équipement, comme sur un vrai bus.
- Chaque contrôleur est sur les deux réseaux. INC-07 le déconnecte de `orca_net` seulement : il
  garde son capteur.
- Noms de réseaux et de conteneurs fixes (`orca_net`, `field_net`, `orca-edge-<id>`).
- `scripts/gen_compose.py` génère le service `simulator` et un contrôleur par bassin.
- Le simulateur rejoint aussi `orca_net`, pour publier `orca/sim/clock` et servir l'API
  d'incidents. Ce n'est pas un équipement de terrain réel : cet accès n'affaiblit pas
  l'isolement des contrôleurs.

## Alternatives écartées

- **Un réseau `field_net` par bassin** : fidèle au rapport, mais une déclaration de réseau de plus
  par bassin pour un isolement que les contrôleurs respectent déjà (chacun ne cible que son
  simulateur).
- **Un seul réseau** : INC-07 couperait aussi le bus de terrain, et le contrôleur perdrait ses
  capteurs.

## Conséquences

- Un contrôleur peut techniquement joindre le serveur Modbus d'un autre bassin. Aucun code ne
  le fait.
- Grâce aux alias, la configuration des contrôleurs (`sim-<id>`, `5020 + index`) est la même
  qu'avec un simulateur par bassin.
- L'hôte n'atteint pas le Modbus des simulateurs ; pour un test manuel, lancer un client dans un
  conteneur rattaché à `field_net`.
