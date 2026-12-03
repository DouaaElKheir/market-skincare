-- =====================================================================
-- Volet 2 (Data Lake) : un compte en LECTURE SEULE pour copier les tables dans le lac.
-- Il lit orders, inventory et payments ; il n'a AUCUN accès au schéma auth (mots de passe hachés).
-- Mot de passe lu dans .env (LAKE_DB_PASSWORD).
-- =====================================================================
\getenv lake_pw LAKE_DB_PASSWORD
SELECT format('CREATE ROLE lake_reader LOGIN PASSWORD %L', :'lake_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lake_reader') \gexec

GRANT CONNECT ON DATABASE market TO lake_reader;
GRANT USAGE ON SCHEMA orders, inventory, payments TO lake_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA orders, inventory, payments TO lake_reader;
-- Les tables créées plus tard dans ces schémas (ex. nouvelle partition mensuelle) seront lisibles aussi
ALTER DEFAULT PRIVILEGES IN SCHEMA orders, inventory, payments GRANT SELECT ON TABLES TO lake_reader;
