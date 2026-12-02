#!/bin/bash
# Создаёт дополнительные БД на том же сервере PostgreSQL.
# POSTGRES_DB (auth) создаётся образом автоматически.
set -e

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    CREATE DATABASE "$MAIN_DB_NAME" OWNER "$POSTGRES_USER";
    CREATE DATABASE "$TEST_DB_NAME" OWNER "$POSTGRES_USER";
    CREATE DATABASE "$NOTIFICATION_DB_NAME" OWNER "$POSTGRES_USER";
EOSQL
