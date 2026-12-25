-- What a confirmation of a sheet pins: which table it reads and how its rows
-- become records. A new column the mapping does not read, the schema pin that
-- follows it, a pause, a display name and the write-back policy change none of
-- that, and whoever adds a column can already change the rows. Unknown columns
-- and nested config keys stay pinned, and so does who approved the mapping: that
-- person's access decides which other projects' records it may link.
CREATE OR REPLACE FUNCTION public.lodge_mapping_input(snapshot jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SECURITY INVOKER
SET search_path=pg_catalog AS $fn$
    SELECT (snapshot - ARRAY['source_writeback','updated_at','schema_fingerprint','name',
            'proposal_id','approved_at',
            'automatic_refresh_paused_at','automatic_refresh_paused_by']::text[])
        || CASE WHEN jsonb_typeof(snapshot->'mapping_config')='object'
            THEN jsonb_build_object('mapping_config',
                (snapshot->'mapping_config') - 'schema_fingerprint')
            ELSE '{}'::jsonb END
$fn$;

-- Withdraw a grant rule's grants only when the edit changed what it gives. A
-- rename leaves them in place; the refresh the edit queues still recomputes them.
CREATE OR REPLACE FUNCTION lodge_private.on_rule_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.enabled = OLD.enabled AND NEW.kind = OLD.kind
        AND NEW.definition = OLD.definition THEN
        RETURN NULL;
    END IF;
    IF OLD.kind = 'grant' THEN
        DELETE FROM public.access_principal_grants
        WHERE project_id = OLD.project_id AND source_id = OLD.id;
    END IF;
    RETURN NULL;
END
$fn$;

-- Withdrawing a sheet's confirmation withdraws every one the rule's version
-- still holds for that sheet, so none that had lapsed can count again later.
CREATE OR REPLACE FUNCTION public.lodge_revoke_access_input_approval(p_project uuid,p_rule uuid,p_approval uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE target public.access_input_approvals%ROWTYPE;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    SELECT * INTO target FROM public.access_input_approvals
        WHERE id=p_approval AND project_id=p_project AND rule_id=p_rule;
    IF target.id IS NULL THEN RETURN false; END IF;
    UPDATE public.access_input_approvals a SET revoked_at=now()
        WHERE a.project_id=p_project AND a.rule_id=p_rule AND a.revoked_at IS NULL
          AND (a.id=target.id OR (target.source_kind='mapping' AND a.source_kind='mapping'
               AND a.mapping_id=target.mapping_id AND a.rule_version=target.rule_version));
    RETURN true;
END
$fn$;

-- Give a rule's new version the confirmations of an earlier version that reads
-- the same content. The caller holds the rule's administration receipt and has
-- checked the person may confirm the rule and which approvals still counted.
--
-- Nothing is reviewed again and nothing new is trusted: each record keeps the
-- digest it was confirmed with, so one that changed since, or that nobody
-- confirmed, still does not match. A sheet is carried only while it is exactly
-- as confirmed. Every carried approval is the saving person's own.
CREATE FUNCTION public.lodge_carry_access_input_approvals(
    p_project uuid, p_rule uuid, p_version integer, p_from uuid[]
) RETURNS TABLE (approval_id uuid, replaces uuid[], source_kind text, mapping_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
#variable_conflict use_column
DECLARE
    rule public.access_rules%ROWTYPE;
    actor uuid;
    source record;
    carried uuid;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    -- Withdrawing takes this lock too, so a confirmation cannot be withdrawn meanwhile.
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    SELECT * INTO rule FROM public.access_rules r
        WHERE r.id=p_rule AND r.project_id=p_project AND r.enabled AND r.version=p_version;
    IF rule.id IS NULL THEN
        RAISE EXCEPTION 'Input approval request is stale or invalid' USING ERRCODE='23514';
    END IF;
    FOR source IN
        SELECT CASE WHEN a.source_kind='mapping' THEN 'mapping' ELSE 'existing' END AS kind,
            a.mapping_id,
            (array_agg(a.materialization_id ORDER BY a.completed_at DESC,a.id))[1] AS materialization,
            (array_agg(a.source_snapshot ORDER BY a.completed_at DESC,a.id))[1] AS snapshot,
            array_agg(a.id ORDER BY a.completed_at DESC,a.id) AS ids
        FROM public.access_input_approvals a
        LEFT JOIN public.tabular_ontology_mappings m
            ON m.id=a.mapping_id AND m.project_id=a.project_id
        WHERE a.id=ANY(p_from) AND a.project_id=p_project AND a.rule_id=p_rule
          AND a.rule_version=(SELECT max(e.rule_version) FROM public.access_input_approvals e
              WHERE e.project_id=p_project AND e.rule_id=p_rule AND e.rule_version<p_version)
          AND a.completed_at IS NOT NULL AND a.revoked_at IS NULL
          AND (a.source_kind<>'mapping' OR (m.status='active'
               AND lodge_private.mapping_branch_open(p_project,m.project_branch_id)
               AND public.lodge_mapping_input(a.source_snapshot->'mapping')
                   =public.lodge_mapping_input(to_jsonb(m))))
        GROUP BY 1,2
    LOOP
        INSERT INTO public.access_input_approvals(tenant_id,project_id,rule_id,rule_version,
            actor_id,source_kind,mapping_id,materialization_id,source_snapshot,completed_at)
        VALUES(rule.tenant_id,p_project,p_rule,p_version,actor,source.kind,source.mapping_id,
            source.materialization,
            CASE WHEN source.kind='mapping' THEN source.snapshot ELSE '{}'::jsonb END,now())
        RETURNING id INTO carried;
        INSERT INTO lodge_private.access_input_evidence(project_id,rule_id,rule_version,
            target_kind,target_id,semantic_digest,approval_id,verified_at)
        SELECT DISTINCT ON (e.target_kind,e.target_id) p_project,p_rule,p_version,
            e.target_kind,e.target_id,e.semantic_digest,carried,e.verified_at
        FROM lodge_private.access_input_evidence e
        WHERE e.approval_id=ANY(source.ids) AND e.rule_id=p_rule
        ORDER BY e.target_kind,e.target_id,e.verified_at DESC
        ON CONFLICT DO NOTHING;
        approval_id:=carried; replaces:=source.ids;
        source_kind:=source.kind; mapping_id:=source.mapping_id;
        RETURN NEXT;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_carry_access_input_approvals(uuid,uuid,integer,uuid[]) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION
            public.lodge_carry_access_input_approvals(uuid,uuid,integer,uuid[]) TO lodge_app;
    END IF;
END
$grants$;
