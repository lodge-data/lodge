-- migration: hot step
-- Audit identifiers remain opaque so deleting a project/source cannot erase
-- the captured decision or block deletion through an unrelated evidence FK.
ALTER TABLE public.access_work DROP CONSTRAINT IF EXISTS access_work_kind_check;
ALTER TABLE public.access_work ADD CONSTRAINT access_work_kind_check CHECK(kind IN (
    'record','principal','rule_apply','rule_remove','rule_preview','check_access','input_approve',
    'sharing_apply','storage_cleanup','source_propagate'));
-- migration: prepared schema
CREATE TABLE lodge_private.access_source_heads (
    adapter text NOT NULL CHECK(adapter IN ('marking','subject')),
    root_source_id uuid NOT NULL,
    source_epoch bigint NOT NULL DEFAULT 0 CHECK(source_epoch>=0),
    source_snapshot jsonb NOT NULL CHECK(jsonb_typeof(source_snapshot)='object'),
    current_generation uuid,
    PRIMARY KEY(adapter,root_source_id)
);
CREATE TABLE lodge_private.access_source_generations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    adapter text NOT NULL CHECK(adapter IN ('marking','subject')),
    root_source_id uuid NOT NULL,
    source_epoch bigint NOT NULL CHECK(source_epoch>0),
    work_id uuid NOT NULL UNIQUE,
    source_snapshot jsonb NOT NULL CHECK(jsonb_typeof(source_snapshot)='object'),
    initiating_evidence jsonb NOT NULL CHECK(jsonb_typeof(initiating_evidence)='object'),
    requested_by uuid,
    requires_removal boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_transaction xid8 NOT NULL DEFAULT pg_current_xact_id(),
    created_statement timestamptz NOT NULL DEFAULT statement_timestamp(),
    prepared_at timestamptz,
    published_at timestamptz,
    UNIQUE(adapter,root_source_id,source_epoch)
);
ALTER TABLE lodge_private.access_source_heads ADD FOREIGN KEY(current_generation)
    REFERENCES lodge_private.access_source_generations(id);
CREATE TABLE lodge_private.access_generation_targets (
    generation_id uuid NOT NULL REFERENCES lodge_private.access_source_generations(id),
    project_id uuid NOT NULL,
    target_kind text NOT NULL,
    target_id uuid NOT NULL,
    operations text[] NOT NULL CHECK(cardinality(operations)>0
        AND array_position(operations,NULL) IS NULL
        AND operations<@ARRAY['read','write','export','embed','agent','aggregate']::text[]),
    PRIMARY KEY(generation_id,project_id,target_kind,target_id)
);
CREATE INDEX ix_access_generation_target ON lodge_private.access_generation_targets
    (project_id,target_kind,target_id,generation_id);
CREATE TABLE lodge_private.access_generation_writers (
    backend_pid integer NOT NULL,
    transaction_id xid8 NOT NULL,
    generation_id uuid NOT NULL REFERENCES lodge_private.access_source_generations(id),
    work_id uuid NOT NULL,
    attempt integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(backend_pid,transaction_id,generation_id)
);
DO $private_tables$
DECLARE relation text;
BEGIN
    FOREACH relation IN ARRAY ARRAY['access_source_heads','access_source_generations',
        'access_generation_targets','access_generation_writers'] LOOP
        EXECUTE format('ALTER TABLE lodge_private.%I ENABLE ROW LEVEL SECURITY',relation);
        EXECUTE format('REVOKE ALL ON lodge_private.%I FROM PUBLIC',relation);
    END LOOP;
END
$private_tables$;
