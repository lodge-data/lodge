-- Read-only preview of the database_bytes attribution used by Lodge metering.
-- Run with: psql "$LODGE_DATABASE_URL" -X -v ON_ERROR_STOP=1 -f scripts/report-tenant-database-storage.sql

WITH relation_stats AS (
    SELECT
        c.oid,
        pg_total_relation_size(c.oid)::numeric AS physical_bytes,
        s.most_common_vals::text AS tenant_values,
        s.most_common_freqs AS tenant_frequencies
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN pg_attribute AS a
      ON a.attrelid = c.oid
     AND a.attname = 'tenant_id'
     AND NOT a.attisdropped
    JOIN pg_stats AS s
      ON s.schemaname = n.nspname
     AND s.tablename = c.relname
     AND s.attname = 'tenant_id'
     AND s.inherited = false
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'm')
), allocated AS (
    SELECT
        trim(both '"' from tenant.value)::uuid AS tenant_id,
        round(relation.physical_bytes * frequency.value)::bigint AS bytes
    FROM relation_stats AS relation
    CROSS JOIN LATERAL unnest(
        string_to_array(trim(both '{}' from relation.tenant_values), ',')
    ) WITH ORDINALITY AS tenant(value, ordinal)
    JOIN LATERAL unnest(relation.tenant_frequencies)
         WITH ORDINALITY AS frequency(value, ordinal)
      USING (ordinal)
)
SELECT
    tenant.name,
    tenant.slug,
    pg_size_pretty(coalesce(sum(allocated.bytes), 0)) AS attributed_database,
    coalesce(sum(allocated.bytes), 0) AS bytes
FROM tenants AS tenant
LEFT JOIN allocated ON allocated.tenant_id = tenant.id
WHERE tenant.deleted_at IS NULL
GROUP BY tenant.id, tenant.name, tenant.slug
ORDER BY coalesce(sum(allocated.bytes), 0) DESC;

SELECT pg_size_pretty(pg_database_size(current_database())) AS database_total;
