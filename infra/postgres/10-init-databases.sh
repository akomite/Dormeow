#!/bin/sh
set -eu

# The official entrypoint runs this against its temporary local server on a new volume.
export PGUSER="$POSTGRES_USER"
export PGDATABASE="$POSTGRES_DB"

psql -X -v ON_ERROR_STOP=1 <<'SQL'
REVOKE CONNECT ON DATABASE postgres, template0, template1 FROM PUBLIC;
SQL

for module in auth finance quotes; do
    case "$module" in
        auth)
            export runtime_password="$AUTH_DB_PASSWORD"
            export migration_password="$AUTH_MIGRATION_PASSWORD"
            ;;
        finance)
            export runtime_password="$FINANCE_DB_PASSWORD"
            export migration_password="$FINANCE_MIGRATION_PASSWORD"
            ;;
        quotes)
            export runtime_password="$QUOTES_DB_PASSWORD"
            export migration_password="$QUOTES_MIGRATION_PASSWORD"
            ;;
    esac

    database="dormeow_$module"
    owner="${database}_migration"
    runtime="${database}_app"
    psql -X -v ON_ERROR_STOP=1 -v database="$database" -v owner="$owner" -v runtime="$runtime" <<'SQL'
\getenv runtime_password runtime_password
\getenv migration_password migration_password
CREATE ROLE :"owner" LOGIN PASSWORD :'migration_password';
CREATE ROLE :"runtime" LOGIN PASSWORD :'runtime_password';
CREATE DATABASE :"database" OWNER :"owner";
REVOKE ALL ON DATABASE :"database" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database" TO :"runtime";
SQL

    psql -X -v ON_ERROR_STOP=1 -d "$database" -v runtime="$runtime" <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"runtime";
SQL
done
