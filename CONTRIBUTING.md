# Contribuer à ORCAS

## Issues

Tout travail part d'une issue, rattachée au milestone de sa séance et étiquetée avec sa piste
(`piste: terrain`, `piste: supervision`, `piste: commun`) et ses composants. Les modèles
« Tâche » et « Bug » sont proposés à la création.

## Branches

Une branche par issue, créée depuis `main` à jour :

```
<type>/<numéro d'issue>-<sujet-court>
```

Exemples : `feat/6-simulateur-complet`, `feat/3-controleur-edge-v0`, `fix/14-rejeu-doublons`.
Le type reprend ceux des commits (`feat`, `fix`, `docs`, `refactor`, `test`, `build`, `ci`,
`chore`).

On ne pousse jamais directement sur `main` : tout passe par une pull request.

## Commits

[Conventional Commits](https://www.conventionalcommits.org/fr/), en français, avec le composant
en portée et le numéro de l'issue :

```
<type>(<composant>): <description à l'impératif ou nominale> (#<issue>)
```

```
feat(edge): filtre médian (#7)
fix(simulator): la sentinelle n'est jamais produite par écrêtage (#16)
docs(contracts): version 2 de la carte Modbus (#6)
```

Composants : `simulator`, `model`, `edge`, `fog`, `twin`, `web`, `infra`, `contracts`, `docs`,
`ci`. Un commit fait une chose et laisse les tests au vert. Le corps du message explique le
pourquoi quand il n'est pas évident.

## Pull requests

- Titre au format d'un commit ; la description suit le modèle (résumé, critères d'acceptation,
  comment tester) et se termine par `Closes #<issue>`.
- **Revue croisée** : chaque pull request est relue et approuvée par l'autre membre de l'équipe
  avant fusion. Les contrats d'interface (`docs/contracts/`) ne changent que par une pull request
  relue par les deux pistes.
- La CI doit être verte. Elle vérifie chaque composant présent : `ruff` et `pytest` pour les
  paquets Python, `cargo fmt`, `clippy` et `cargo test` pour l'edge, le build de l'interface web.
- Fusion par *merge commit* (seule méthode autorisée sur `main`). Supprimer la branche ensuite.

## Vérifier en local avant de pousser

```bash
# Python (model, simulator, fog…), depuis le dossier du paquet
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest
# PowerShell : .venv\Scripts\ruff check . ; .venv\Scripts\ruff format --check . ; .venv\Scripts\pytest

# Edge
cd edge && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test

# Interface web
cd web && npm ci && npm run build
```
