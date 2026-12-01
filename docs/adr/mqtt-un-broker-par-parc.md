# MQTT avec un broker Mosquitto par parc

- Statut : acceptée
- Date : 2026-12-01
- Contexte : issue #4

## Contexte

Le contrôleur de bassin publie vers le serveur de parc (rapports, états, alertes) et en reçoit
des commandes, des configurations et des déclarations de maintenance. Ces flux n'ont pas les
mêmes exigences : les alertes ne doivent pas être perdues, la télémétrie peut l'être, les
commandes ne doivent pas être rejouées. Le trafic est faible : environ 0,2 message par seconde
pour 30 bassins (rapport Data, §3.2).

Le broker doit aussi porter la détection de présence (*Last Will*) et les messages *retained*
(état, configuration, maintenance), dont dépendent les flux F4, F8 et F13.

## Décision

Un broker MQTT par parc, [Eclipse Mosquitto](https://mosquitto.org/) 2. Le POC simule un seul
parc (`parc-nice`), donc un seul broker, sur `orca_net`.

- QoS par flux selon `docs/contracts/mqtt-topics.md` : 0 pour la télémétrie, 1 pour les alertes
  et la présence, 2 pour les commandes.
- Persistance activée, pour conserver les messages *retained* et les sessions au redémarrage.
- Pas d'authentification : le port n'est publié que sur `127.0.0.1`. mTLS et révocation sont
  hors périmètre du POC et présentés en soutenance seulement.

## Alternatives écartées

- **Journal distribué (Kafka)** : son rejeu d'historique ne sert à rien pour un parc qui produit
  moins d'un message par seconde, et son empreinte est élevée.
- **File de messages d'entreprise (RabbitMQ)** : priorités natives, mais ni *Last Will* ni
  messages *retained*, et une exploitation plus lourde.
- **Pub/sub temps réel** : la contrainte temps réel est dans le contrôleur, pas sur le réseau
  (rapport d'architecture, §7.5).

## Conséquences

- MQTT n'offre aucune priorité entre messages : la criticité passe par des topics séparés
  (`alert/{severity}`) et par l'ordre de rejeu du tampon de l'edge.
- La livraison « au moins une fois » crée des doublons : le fog écrit en
  `INSERT … ON CONFLICT DO NOTHING` sur les clés d'idempotence du contrat.
- Le broker n'est pas dans le chemin critique : un bassin continue de réguler s'il tombe.
- Sans authentification, tout conteneur de `orca_net` peut publier n'importe où.
