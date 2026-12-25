-- Asking for a sheet to be confirmed no longer waits behind a running rule pass.
-- The request read the rule row FOR UPDATE, and a rule pass holds that row
-- locked for its whole run, so pressing Confirm hung for as long as the pass
-- took. The approval records the rule version it was asked against and is
-- current only while that version is, so a rule edited meanwhile leaves an
-- approval that simply never counts. No lock is needed for that.
CREATE OR REPLACE FUNCTION lodge_request_access_input_approval(p_project uuid,p_rule uuid,p_version integer,
    p_kind text,p_mapping uuid DEFAULT NULL,p_materialization uuid DEFAULT NULL) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule public.access_rules%ROWTYPE; approval uuid:=gen_random_uuid(); actor uuid;
    snapshot jsonb:='{}'::jsonb; mapping public.tabular_ontology_mappings%ROWTYPE; materialization public.asset_materializations%ROWTYPE;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    SELECT * INTO rule FROM public.access_rules WHERE id=p_rule AND project_id=p_project AND enabled AND version=p_version;
    IF rule.id IS NULL OR p_kind NOT IN ('existing','mapping') THEN
        RAISE EXCEPTION 'Input approval request is stale or invalid' USING ERRCODE='23514';
    END IF;
    IF p_kind='mapping' THEN
        SELECT * INTO mapping FROM public.tabular_ontology_mappings WHERE id=p_mapping AND project_id=p_project
            AND status='active' FOR SHARE;
        -- A merge or archive of the branch waits for this approval, then ends it.
        PERFORM 1 FROM public.project_branches WHERE id=mapping.project_branch_id FOR SHARE;
        SELECT * INTO materialization FROM public.asset_materializations WHERE id=p_materialization
            AND project_id=p_project AND asset_kind='datatable' AND asset_id=mapping.datatable_id
            AND (project_branch_id IS NULL OR project_branch_id=mapping.project_branch_id) FOR SHARE;
        IF mapping.id IS NULL OR materialization.id IS NULL
            OR NOT lodge_private.mapping_branch_open(p_project,mapping.project_branch_id) THEN
            RAISE EXCEPTION 'Choose an active mapping and its exact input revision' USING ERRCODE='23514';
        END IF;
        snapshot:=jsonb_build_object('mapping',to_jsonb(mapping),'materialization',to_jsonb(materialization));
    ELSIF p_mapping IS NOT NULL OR p_materialization IS NOT NULL THEN
        RAISE EXCEPTION 'Existing input approval cannot name a mapping' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.access_input_approvals(id,tenant_id,project_id,rule_id,rule_version,actor_id,source_kind,
        mapping_id,materialization_id,source_snapshot)
    VALUES(approval,rule.tenant_id,p_project,p_rule,p_version,actor,p_kind,p_mapping,p_materialization,snapshot);
    INSERT INTO public.access_work(tenant_id,project_id,kind,payload,requested_by)
    VALUES(rule.tenant_id,p_project,'input_approve',jsonb_build_object('approval_id',approval),actor);
    RETURN approval;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_request_access_input_approval(uuid,uuid,integer,text,uuid,uuid) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_request_access_input_approval(uuid,uuid,integer,text,uuid,uuid) TO lodge_app;
    END IF;
END
$grants$;

-- Which sheet wrote the unreviewed input that holds a record. A sheet is an
-- active tabular mapping; the zero id stands for an input edited in Lodge.
-- Rows outlive released holds harmlessly: every reader joins the live hold.
CREATE TABLE lodge_private.access_hold_sources (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL REFERENCES public.access_rules(id) ON DELETE CASCADE,
    target_kind text NOT NULL,
    instance_id uuid NOT NULL,
    mapping_id uuid NOT NULL,
    PRIMARY KEY (project_id, rule_id, target_kind, instance_id, mapping_id)
);
CREATE INDEX ix_access_hold_sources_target
    ON lodge_private.access_hold_sources (project_id, target_kind, instance_id);
ALTER TABLE lodge_private.access_hold_sources ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.access_hold_sources FROM PUBLIC;

-- For one project in the caller's tenant: each rule's held records, by the
-- sheet whose unreviewed input holds them (NULL when no sheet was recorded,
-- such as a record still waiting for its first check). Ids and counts only.
CREATE FUNCTION public.lodge_access_waiting_sources(p_project uuid)
RETURNS TABLE (rule_id uuid, mapping_id uuid, records bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT h.rule_id, s.mapping_id, count(DISTINCT (h.target_kind, h.target_id))
    FROM lodge_private.access_record_holds h
    JOIN public.projects p ON p.id = h.project_id
        AND p.tenant_id::text = current_setting('lodge.tenant_id', true)
    LEFT JOIN lodge_private.access_hold_sources s ON s.project_id = h.project_id
        AND s.rule_id = h.rule_id AND s.target_kind = h.target_kind
        AND s.instance_id = h.instance_id
    WHERE h.project_id = p_project AND h.source_kind = 'rule'
    GROUP BY h.rule_id, s.mapping_id
$fn$;

-- How many records of the project are hidden while access is checked, counted once each.
CREATE FUNCTION public.lodge_access_hidden_records(p_project uuid)
RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT count(DISTINCT (h.target_kind, h.target_id))
    FROM lodge_private.access_record_holds h
    JOIN public.projects p ON p.id = h.project_id
        AND p.tenant_id::text = current_setting('lodge.tenant_id', true)
    WHERE h.project_id = p_project
$fn$;

-- Which of these items of the project are hidden while access is checked, so
-- a page can say "hidden until someone confirms" instead of "not found".
CREATE FUNCTION public.lodge_access_held_items(p_project uuid, p_kind text, p_ids uuid[])
RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT DISTINCT h.target_id
    FROM lodge_private.access_record_holds h
    JOIN public.projects p ON p.id = h.project_id
        AND p.tenant_id::text = current_setting('lodge.tenant_id', true)
    WHERE h.project_id = p_project AND h.target_kind = p_kind AND h.target_id = ANY(p_ids)
$fn$;

REVOKE ALL ON FUNCTION public.lodge_access_waiting_sources(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_access_held_items(uuid,text,uuid[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_access_hidden_records(uuid) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
    GRANT EXECUTE ON FUNCTION public.lodge_access_waiting_sources(uuid) TO lodge_app;
    GRANT EXECUTE ON FUNCTION public.lodge_access_hidden_records(uuid) TO lodge_app;
    GRANT EXECUTE ON FUNCTION public.lodge_access_held_items(uuid,text,uuid[]) TO lodge_app;
END IF; END $grant$;
