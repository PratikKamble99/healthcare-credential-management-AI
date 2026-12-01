#!/bin/sh
# Runs once, on first start with an empty data volume.
# Creates the login roles and database (DATABASE.md §5). Grants and RLS come from migrations (T1.5).
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v migrator_pw="$DB_APP_MIGRATOR_PASSWORD" \
  -v rw_pw="$DB_APP_RW_PASSWORD" \
  -v reader_pw="$DB_SQL_READER_PASSWORD" <<'SQL'
CREATE ROLE app_migrator LOGIN PASSWORD :'migrator_pw';
CREATE ROLE app_rw LOGIN PASSWORD :'rw_pw';
CREATE ROLE sql_reader LOGIN PASSWORD :'reader_pw';

CREATE DATABASE hc_credentials OWNER app_migrator;
REVOKE ALL ON DATABASE hc_credentials FROM PUBLIC;
GRANT CONNECT ON DATABASE hc_credentials TO app_migrator, app_rw, sql_reader;

\connect hc_credentials
-- Needs superuser, so it is created here rather than in a migration.
CREATE EXTENSION IF NOT EXISTS vector;
SQL
