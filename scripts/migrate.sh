#!/bin/sh
# Applique, dans l'ordre alphabétique, les migrations de fog/migrations/ pas encore appliquées.
#
# Chaque migration s'exécute dans une transaction avec son enregistrement dans `schema_migration` :
# elle est appliquée entièrement ou pas du tout, et jamais deux fois. Relancer le script sans
# nouvelle migration ne change rien.
#
# La connexion se configure par les variables libpq (PGHOST, PGUSER, PGPASSWORD, PGDATABASE).
# Lancé par le service `db-migrate` de compose.yml ; utilisable à la main avec un `psql` local.

set -eu

DIR="${MIGRATIONS_DIR:-/migrations}"

# Les NOTICE (« relation already exists, skipping ») noient les logs ; les erreurs restent.
export PGOPTIONS="${PGOPTIONS:-} -c client_min_messages=warning"

run_psql() {
  psql --no-psqlrc --quiet --set ON_ERROR_STOP=1 "$@"
}

run_psql --command "CREATE TABLE IF NOT EXISTS schema_migration (
  name text PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
)"

for file in "$DIR"/*.sql; do
  [ -e "$file" ] || continue
  name=$(basename "$file")
  applied=$(run_psql --tuples-only --no-align \
    --command "SELECT 1 FROM schema_migration WHERE name = '$name'")
  if [ "$applied" = "1" ]; then
    echo "déjà appliquée : $name"
    continue
  fi
  echo "application : $name"
  run_psql --single-transaction --file "$file" \
    --command "INSERT INTO schema_migration (name) VALUES ('$name')"
done

echo "migrations à jour"
