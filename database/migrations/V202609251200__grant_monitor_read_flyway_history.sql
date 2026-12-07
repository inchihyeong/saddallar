-- Read-only schema version checks (db-schema-check, database-migrate post-check)
-- run as the CNPG managed role saddallar_monitor (pg_monitor only). Grant it
-- SELECT on the Flyway history table and nothing else.
--
-- Conditional: the role exists only in the CNPG cluster. Databases without it
-- (database-verify's throwaway PostgreSQL service) skip the grant.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'saddallar_monitor') THEN
        GRANT SELECT ON TABLE flyway_schema_history TO saddallar_monitor;
    END IF;
END
$$;
