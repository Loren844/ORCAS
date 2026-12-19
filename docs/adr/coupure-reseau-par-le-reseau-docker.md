# Coupure réseau d'un bassin par le réseau Docker

- Statut : acceptée
- Date : 2026-12-19
- Contexte : issue #16 (INC-07)

## Contexte

INC-07 doit montrer qu'un bassin qui perd sa liaison vers le parc passe `HORS LIGNE` au serveur de
parc, continue de réguler, met ses messages en tampon et les rejoue sans doublon au retour. La
coupure doit se déclencher depuis la console d'incidents, par une requête HTTP à l'API du
simulateur, et ne toucher qu'un bassin.

## Décision

L'API d'incidents déconnecte le conteneur `orca-edge-{tank}` du réseau de site `orca_net` par
l'API du démon Docker (`docker network disconnect`), et l'y reconnecte au retour. Le simulateur
monte la socket `/var/run/docker.sock` et tourne en `root` dans son conteneur pour y accéder.

Le contrôleur garde `field_net` (voir [l'ADR des réseaux](reseaux-site-et-bus-de-terrain.md)) :
il lit toujours ses capteurs et régule. Pour lui, le broker devient injoignable, exactement comme
lors d'une coupure de câble ou d'une panne de commutateur.

## Alternatives écartées

- **Arrêter le broker ou le fog** : coupe tous les bassins, pas un seul.
- **ACL Mosquitto ou règle dans le contrôleur** (« faire comme si » le réseau était coupé) : le
  contrôleur saurait qu'il est coupé, et le test ne prouverait plus rien sur la détection par
  *Last Will* et par absence de rapport, ni sur la reconnexion réelle de la bibliothèque MQTT.
- **`tc netem` / `iptables` dans le conteneur de l'edge** : demande `NET_ADMIN` et des outils dans
  l'image de l'edge, qui n'a pas à les porter ; plus fin (perte partielle, latence), mais inutile
  pour INC-07.
- **Appeler la CLI `docker`** : il faudrait l'installer dans l'image du simulateur ; le client
  Python `docker` parle directement à la socket.

## Conséquences

- La socket Docker donne au simulateur un contrôle total du démon, donc de l'hôte. C'est acceptable
  pour un POC lancé en local ; en production, la coupure viendrait du réseau réel et cette API
  n'existerait pas. Le port de l'API n'est publié que sur `127.0.0.1`.
- Hors Docker (simulateur lancé à la main), la coupure répond `503` si le démon est injoignable ;
  les autres incidents fonctionnent.
- Le nom du réseau (`orca_net`) et des conteneurs (`orca-edge-{tank}`) sont fixes : `compose.yml`
  et `scripts/gen_compose.py` les nomment explicitement.
