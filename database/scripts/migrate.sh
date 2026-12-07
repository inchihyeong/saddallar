#!/usr/bin/env bash
set -euo pipefail

database_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

if [[ -f "${database_dir}/.env" ]]; then
    set -a
    source "${database_dir}/.env"
    set +a
fi

for name in DB_URL DB_USER DB_PASSWORD; do
    if [[ -z "${!name:-}" ]]; then
        echo "${name} must be set. Copy database/.env.example and export its values." >&2
        exit 1
    fi
done

flyway_db_url="$DB_URL"
case "$DB_URL" in
    jdbc:postgresql://localhost:*)
        flyway_db_url="jdbc:postgresql://host.docker.internal:${DB_URL#jdbc:postgresql://localhost:}"
        ;;
    jdbc:postgresql://127.0.0.1:*)
        flyway_db_url="jdbc:postgresql://host.docker.internal:${DB_URL#jdbc:postgresql://127.0.0.1:}"
        ;;
esac

if [[ "$flyway_db_url" != jdbc:postgresql://host.docker.internal:* ]] && [[ "${ALLOW_NON_LOCAL_DB:-}" != "1" ]]; then
    echo "Refusing a non-local DB_URL. Set ALLOW_NON_LOCAL_DB=1 only after an approved environment-specific migration plan." >&2
    exit 1
fi

docker run --rm \
    --add-host=host.docker.internal:host-gateway \
    -v "${database_dir}/migrations:/flyway/sql:ro" \
    "${FLYWAY_IMAGE:-flyway/flyway:11.15.0}" \
    -url="$flyway_db_url" \
    -user="$DB_USER" \
    -password="$DB_PASSWORD" \
    -connectRetries=5 \
    -locations=filesystem:/flyway/sql \
    migrate
