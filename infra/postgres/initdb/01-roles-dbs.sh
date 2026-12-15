#!/bin/bash
# Chỉ chạy khi volume rỗng (docker-entrypoint-initdb.d). Đổi gì ở đây = xóa volume hoặc viết migration.
set -euo pipefail

for v in CDC_PASSWORD INGEST_DB_PASSWORD APP_DB_PASSWORD AIRFLOW_DB_PASSWORD \
         LITELLM_DB_PASSWORD LANGFUSE_DB_PASSWORD AGENT_DB_PASSWORD; do
  [ -n "${!v:-}" ] || { echo "thiếu biến $v" >&2; exit 1; }
done

# Mật khẩu truyền qua biến psql (:'x') để được quote đúng, không ghép chuỗi SQL.
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -v cdc_pw="$CDC_PASSWORD" -v ingest_pw="$INGEST_DB_PASSWORD" -v app_pw="$APP_DB_PASSWORD" \
  -v airflow_pw="$AIRFLOW_DB_PASSWORD" -v litellm_pw="$LITELLM_DB_PASSWORD" \
  -v langfuse_pw="$LANGFUSE_DB_PASSWORD" -v agent_pw="$AGENT_DB_PASSWORD" <<'SQL'
CREATE ROLE cdc         LOGIN REPLICATION PASSWORD :'cdc_pw';
CREATE ROLE ingest      LOGIN PASSWORD :'ingest_pw';
CREATE ROLE agent_app   LOGIN PASSWORD :'app_pw';
CREATE ROLE airflow     LOGIN PASSWORD :'airflow_pw';
CREATE ROLE litellm     LOGIN PASSWORD :'litellm_pw';
CREATE ROLE langfuse    LOGIN PASSWORD :'langfuse_pw';
CREATE ROLE agent_state LOGIN PASSWORD :'agent_pw';

CREATE DATABASE airflow  OWNER airflow;
CREATE DATABASE litellm  OWNER litellm;
CREATE DATABASE langfuse OWNER langfuse;
CREATE DATABASE agent    OWNER agent_state;

-- Mỗi role chỉ vào được DB của mình
REVOKE CONNECT ON DATABASE capstone, airflow, litellm, langfuse, agent FROM PUBLIC;
GRANT CONNECT ON DATABASE capstone TO cdc, ingest, agent_app;
GRANT CONNECT ON DATABASE airflow  TO airflow;
GRANT CONNECT ON DATABASE litellm  TO litellm;
GRANT CONNECT ON DATABASE langfuse TO langfuse;
GRANT CONNECT ON DATABASE agent    TO agent_state;
SQL
