\set ON_ERROR_STOP on
\getenv agent_password AGENT_DB_PASSWORD
SELECT 'CREATE ROLE agent_state LOGIN'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_state') \gexec
ALTER ROLE agent_state PASSWORD :'agent_password';
SELECT 'CREATE DATABASE agent OWNER agent_state'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'agent') \gexec
