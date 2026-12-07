-- Flyway history for verify-schema-version.sh (read-only, one SELECT).
-- Requires only SELECT on flyway_schema_history (granted to saddallar_monitor
-- by V202609251200__grant_monitor_read_flyway_history.sql).
SELECT json_build_object(
  'in_recovery', pg_is_in_recovery(),
  'rows', (SELECT coalesce(json_agg(json_build_object(
    'installed_rank', installed_rank, 'version', version, 'type', type,
    'script', script, 'success', success) ORDER BY installed_rank), '[]'::json)
    FROM flyway_schema_history))
