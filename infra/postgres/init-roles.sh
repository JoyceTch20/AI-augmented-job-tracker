#!/bin/sh
# Runs once when the Postgres container initialises an empty data directory.
# Creates the migration owner and the least-privilege runtime role (no BYPASSRLS).
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE ROLE careerpilot_owner LOGIN PASSWORD '${CP_OWNER_PASSWORD}';
CREATE ROLE careerpilot_app LOGIN PASSWORD '${CP_APP_PASSWORD}' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE careerpilot OWNER careerpilot_owner;
SQL
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname careerpilot <<SQL
CREATE EXTENSION IF NOT EXISTS vector;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO careerpilot_owner;
SQL
