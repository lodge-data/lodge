-- A table promoted from a file a person uploaded to the Library is an upload,
-- the same as one sent to POST /api/tables/upload. Promotion stamped no
-- producer, which the replace path reads as "some transform, model or stream
-- writes this table", so the next day's export of the same file could not
-- become the table's next version. Promotion now stamps 'upload'; this marks
-- the tables it already made, and the branch working copies of those tables,
-- which copied the empty producer from Main.
--
-- updated_at is left as it was: the table's rows and schema did not change.
WITH promoted AS (
    SELECT DISTINCT e.downstream_id AS id
    FROM asset_edges e
    WHERE e.upstream_kind = 'file' AND e.downstream_kind = 'datatable'
      AND e.edge_type = 'produces' AND e.edge_metadata->>'source' = 'file_promotion'
), copies AS (
    SELECT DISTINCT c.resource_id AS id
    FROM project_branch_changes c
    JOIN promoted p ON p.id = c.logical_resource_id
    WHERE c.resource_kind = 'datatable' AND c.resource_id <> c.logical_resource_id
)
UPDATE data_tables d SET producer_kind = 'upload'
WHERE d.producer_kind IS NULL AND d.connector_config_id IS NULL
  AND d.id IN (SELECT id FROM promoted UNION SELECT id FROM copies);
