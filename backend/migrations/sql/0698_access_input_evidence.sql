-- Input evidence is private, exact to a rule version and semantic input values.
-- Content written before a grant rule existed is untrusted until reviewed.
CREATE TABLE public.access_input_approvals (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL,
    rule_version integer NOT NULL,
    rule_definition jsonb NOT NULL DEFAULT '{}'::jsonb,
    actor_id uuid NOT NULL,
    source_kind text NOT NULL CHECK(source_kind IN ('existing','mapping','edit','migration')),
    mapping_id uuid,
    materialization_id uuid,
    source_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    completed_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK((source_kind='mapping')=(mapping_id IS NOT NULL AND materialization_id IS NOT NULL))
);
CREATE FUNCTION lodge_private.guard_input_approval_identity() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule public.access_rules%ROWTYPE;
BEGIN
    IF TG_OP='INSERT' THEN
        SELECT * INTO rule FROM public.access_rules WHERE id=NEW.rule_id AND enabled AND version=NEW.rule_version;
        IF rule.id IS NULL OR rule.project_id IS DISTINCT FROM NEW.project_id OR rule.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
            RAISE EXCEPTION 'Input approval must match the exact current rule' USING ERRCODE='23514';
        END IF;
        NEW.rule_definition:=rule.definition;
    ELSIF (to_jsonb(NEW)-ARRAY['completed_at','revoked_at']) IS DISTINCT FROM
          (to_jsonb(OLD)-ARRAY['completed_at','revoked_at'])
       OR (OLD.completed_at IS NOT NULL AND NEW.completed_at IS DISTINCT FROM OLD.completed_at)
       OR (OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at) THEN
        RAISE EXCEPTION 'Input approval evidence is immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_input_approval_identity BEFORE INSERT OR UPDATE ON public.access_input_approvals
FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_input_approval_identity();
CREATE UNIQUE INDEX uq_access_input_edit_approval ON public.access_input_approvals
    (rule_id,rule_version,actor_id) WHERE source_kind='edit' AND revoked_at IS NULL;
CREATE TABLE lodge_private.access_input_evidence (
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL REFERENCES access_rules(id) ON DELETE CASCADE,
    rule_version integer NOT NULL,
    target_kind text NOT NULL,
    target_id uuid NOT NULL,
    semantic_digest text NOT NULL,
    approval_id uuid NOT NULL REFERENCES access_input_approvals(id) ON DELETE CASCADE,
    verified_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(rule_id,rule_version,target_kind,target_id)
);
CREATE INDEX ix_access_input_evidence_approval ON lodge_private.access_input_evidence(approval_id);

CREATE FUNCTION lodge_private.access_input_projection(p_definition jsonb,p_kind text,p_row jsonb)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY INVOKER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE result jsonb := '{}'::jsonb; path text[]; identifiers jsonb;
BEGIN
    IF p_kind='asset_edge' THEN
        RETURN p_row - ARRAY['created_at','updated_at','edge_metadata'];
    END IF;
    FOREACH path SLICE 1 IN ARRAY ARRAY[
        ARRAY['id'],ARRAY['project_id'],ARRAY['tenant_id'],ARRAY['entity_type'],
        ARRAY['relationship_type'],ARRAY['from_entity_id'],ARRAY['to_entity_id'],
        ARRAY['archived_at'],ARRAY['project_branch_id']
    ] LOOP
        result := result || jsonb_build_object(path::text,p_row #> path);
    END LOOP;
    FOR path IN
        SELECT ARRAY(SELECT jsonb_array_elements_text(v->'path'))
          FROM jsonb_path_query(p_definition,'$.** ? (@.source == "field")') v
        UNION SELECT ARRAY(SELECT jsonb_array_elements_text(v->'path'))
          FROM jsonb_array_elements(p_definition->'selector'->'conditions') v
    LOOP
        result := result || jsonb_build_object(path::text,p_row #> path);
    END LOOP;
    IF p_kind='entity' AND jsonb_path_exists(p_definition,'$.** ? (@.source == "identifier")') THEN
        IF to_regprocedure('lodge_private.identifier_input_facts(uuid,uuid,jsonb)') IS NOT NULL THEN
            EXECUTE 'SELECT lodge_private.identifier_input_facts($1,$2,$3)' INTO identifiers
                USING (p_row->>'project_id')::uuid,(p_row->>'id')::uuid,p_definition;
        END IF;
        result:=result || jsonb_build_object('verified_identifiers',coalesce(identifiers,'{}'::jsonb));
    END IF;
    RETURN result;
END
$fn$;
CREATE FUNCTION lodge_private.access_input_digest(p_definition jsonb,p_kind text,p_row jsonb)
RETURNS text LANGUAGE sql STABLE SECURITY INVOKER
SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(convert_to(
        lodge_private.access_input_projection(p_definition,p_kind,p_row)::text,'UTF8'),'sha256'),'hex')
$fn$;

-- Only the owner worker or migrations can attest evidence. Ordinary content DML
-- reaches this helper solely through the statement guard's verified receipt.
CREATE FUNCTION lodge_private.attest_access_inputs(p_approval uuid,p_kind text,p_rows jsonb)
RETURNS integer LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE approval public.access_input_approvals%ROWTYPE; rule public.access_rules%ROWTYPE; written integer;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM pg_roles r JOIN pg_class c ON c.oid='access_rules'::regclass
        WHERE r.rolname=current_user AND (r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid,c.relowner,'USAGE'))) THEN
        RAISE EXCEPTION 'Trusted input approval worker required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO approval FROM public.access_input_approvals WHERE id=p_approval AND revoked_at IS NULL;
    SELECT * INTO rule FROM public.access_rules WHERE id=approval.rule_id AND project_id=approval.project_id
        AND enabled AND version=approval.rule_version;
    IF rule.id IS NULL THEN RAISE EXCEPTION 'Input approval is stale' USING ERRCODE='23514'; END IF;
    INSERT INTO lodge_private.access_input_evidence(project_id,rule_id,rule_version,target_kind,target_id,semantic_digest,approval_id)
    SELECT rule.project_id,rule.id,rule.version,p_kind,(item->>'id')::uuid,
        lodge_private.access_input_digest(rule.definition,p_kind,item),approval.id
      FROM jsonb_array_elements(p_rows) item
      WHERE (item->>'project_id')::uuid=rule.project_id
    ON CONFLICT(rule_id,rule_version,target_kind,target_id) DO UPDATE SET
        semantic_digest=EXCLUDED.semantic_digest,approval_id=EXCLUDED.approval_id,verified_at=now();
    GET DIAGNOSTICS written=ROW_COUNT;
    RETURN written;
END
$fn$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
REVOKE ALL ON lodge_private.access_input_evidence FROM PUBLIC;

CREATE FUNCTION lodge_request_access_input_approval(p_project uuid,p_rule uuid,p_version integer,
    p_kind text,p_mapping uuid DEFAULT NULL,p_materialization uuid DEFAULT NULL) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule public.access_rules%ROWTYPE; approval uuid:=gen_random_uuid(); actor uuid;
    snapshot jsonb:='{}'::jsonb; mapping public.tabular_ontology_mappings%ROWTYPE; materialization public.asset_materializations%ROWTYPE;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    SELECT * INTO rule FROM public.access_rules WHERE id=p_rule AND project_id=p_project AND enabled AND version=p_version FOR UPDATE;
    IF rule.id IS NULL OR p_kind NOT IN ('existing','mapping') THEN
        RAISE EXCEPTION 'Input approval request is stale or invalid' USING ERRCODE='23514';
    END IF;
    IF p_kind='mapping' THEN
        SELECT * INTO mapping FROM public.tabular_ontology_mappings WHERE id=p_mapping AND project_id=p_project
            AND project_branch_id IS NULL AND status='active' FOR SHARE;
        SELECT * INTO materialization FROM public.asset_materializations WHERE id=p_materialization
            AND project_id=p_project AND project_branch_id IS NULL AND asset_kind='datatable'
            AND asset_id=mapping.datatable_id FOR SHARE;
        IF mapping.id IS NULL OR materialization.id IS NULL THEN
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
CREATE FUNCTION lodge_revoke_access_input_approval(p_project uuid,p_rule uuid,p_approval uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    UPDATE public.access_input_approvals SET revoked_at=coalesce(revoked_at,now())
        WHERE id=p_approval AND project_id=p_project AND rule_id=p_rule;
    IF NOT FOUND THEN RETURN false; END IF;
    PERFORM lodge_private.revoke_rule_grants(p_project);
    PERFORM lodge_private.enqueue_principal_work(NULL,p_project,NULL,NULL);
    RETURN true;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_request_access_input_approval(uuid,uuid,integer,text,uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_revoke_access_input_approval(uuid,uuid,uuid) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_request_access_input_approval(uuid,uuid,integer,text,uuid,uuid),
            lodge_revoke_access_input_approval(uuid,uuid,uuid) TO lodge_app;
    END IF;
END
$grants$;
CREATE TABLE lodge_private.access_work_diagnostics (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    work_id uuid NOT NULL REFERENCES public.access_work(id) ON DELETE CASCADE,
    error_text text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON lodge_private.access_work_diagnostics FROM PUBLIC;
CREATE FUNCTION lodge_private.attest_guarded_access_inputs(p_rule uuid,p_version integer,p_kind text,p_rows jsonb)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule public.access_rules%ROWTYPE; actor uuid; approval uuid; group_row record; ordinary jsonb:='[]'::jsonb;
BEGIN
    IF p_rows IS NULL OR jsonb_array_length(p_rows)=0 THEN RETURN; END IF;
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    IF actor IS NULL THEN RETURN; END IF;
    SELECT * INTO rule FROM public.access_rules WHERE id=p_rule AND version=p_version AND enabled;
    IF EXISTS(SELECT 1 FROM lodge_private.access_admin_receipts WHERE backend_pid=pg_backend_pid()
        AND transaction_id=pg_current_xact_id()::text AND project_id=rule.project_id AND operation='source_inputs') THEN
        FOR group_row IN SELECT source_approval,jsonb_agg(item) AS rows FROM (
            SELECT item,lodge_private.grant_input_source_approval(rule.project_id,rule.id,p_kind,item) AS source_approval
            FROM jsonb_array_elements(p_rows) item
        ) candidates GROUP BY source_approval LOOP
            IF group_row.source_approval IS NOT NULL THEN
                PERFORM lodge_private.attest_access_inputs(group_row.source_approval,p_kind,group_row.rows);
            ELSE ordinary:=group_row.rows; END IF;
        END LOOP;
    ELSE ordinary:=p_rows; END IF;
    IF jsonb_array_length(ordinary)=0 THEN RETURN; END IF;
    INSERT INTO public.access_input_approvals(tenant_id,project_id,rule_id,rule_version,actor_id,source_kind,completed_at)
    VALUES(rule.tenant_id,rule.project_id,rule.id,rule.version,actor,'edit',now())
    ON CONFLICT(rule_id,rule_version,actor_id) WHERE source_kind='edit' AND revoked_at IS NULL
    DO UPDATE SET completed_at=access_input_approvals.completed_at RETURNING id INTO approval;
    PERFORM lodge_private.attest_access_inputs(approval,p_kind,ordinary);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.attest_guarded_access_inputs(uuid,integer,text,jsonb) FROM PUBLIC;
CREATE TRIGGER lodge_access_input_authority_change AFTER INSERT OR UPDATE OR DELETE ON public.access_key_authorities
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_principal_input_change();
CREATE TRIGGER lodge_access_input_approval_change AFTER INSERT OR UPDATE OR DELETE ON public.access_input_approvals
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_principal_input_change();
CREATE TRIGGER lodge_access_input_actor_change AFTER UPDATE OF is_active,is_admin,tenant_id ON public.users
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_principal_input_change();
CREATE TRIGGER lodge_access_input_role_change AFTER UPDATE OR DELETE ON public.role_definitions
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_principal_input_change();
CREATE TRIGGER lodge_access_input_mapping_change AFTER UPDATE OR DELETE ON public.tabular_ontology_mappings
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_principal_input_change();
CREATE FUNCTION lodge_private.on_project_authority_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NEW.owner_id IS NOT DISTINCT FROM OLD.owner_id
        AND NEW.tenant_id IS NOT DISTINCT FROM OLD.tenant_id THEN RETURN NULL; END IF;
    PERFORM lodge_private.revoke_rule_grants(NEW.id);
    PERFORM lodge_private.enqueue_principal_work(NEW.tenant_id,NEW.id,NULL,NULL);
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.on_project_authority_change() FROM PUBLIC;
CREATE TRIGGER lodge_access_project_authority_change AFTER UPDATE OF owner_id,tenant_id ON public.projects
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_project_authority_change();
CREATE FUNCTION lodge_private.grant_input_source_approval(p_project uuid,p_rule uuid,p_kind text,p_row jsonb)
RETURNS uuid LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT approval.id FROM public.access_input_approvals approval
    JOIN public.access_rules rule ON rule.id=approval.rule_id AND rule.version=approval.rule_version AND rule.enabled
    JOIN public.tabular_ontology_mappings mapping ON mapping.id=approval.mapping_id AND mapping.project_id=p_project
    JOIN public.asset_materializations materialization ON materialization.id=approval.materialization_id
    JOIN public.tabular_ontology_materialization_runs run ON run.mapping_id=mapping.id AND run.project_id=p_project
    WHERE approval.project_id=p_project AND approval.rule_id=p_rule AND approval.source_kind='mapping'
      AND approval.completed_at IS NOT NULL AND approval.revoked_at IS NULL
      AND mapping.project_branch_id IS NULL AND mapping.status='active'
      AND materialization.project_id=p_project AND materialization.project_branch_id IS NULL
      AND materialization.asset_kind='datatable' AND materialization.asset_id=mapping.datatable_id
      AND materialization.metadata_json->>'transaction_id'=run.source_transaction_id::text
      AND approval.source_snapshot=jsonb_build_object('mapping',to_jsonb(mapping),'materialization',to_jsonb(materialization))
      AND run.project_branch_id IS NULL AND run.status IN ('running','stalled')
      AND run.cancel_requested_at IS NULL AND (run.deadline_at IS NULL OR run.deadline_at>statement_timestamp())
      AND run.lease_expires_at>statement_timestamp() AND run.lease_token IS NOT NULL
      AND public.lodge_access_admin_write_allowed(p_project,'source_inputs',
          approval.id::text||':'||run.id::text||':'||run.lease_token::text||':'||p_kind||':'||(p_row->>'id'))
    ORDER BY approval.created_at DESC,approval.id LIMIT 1
$fn$;
CREATE FUNCTION lodge_private.grant_input_write_allowed(p_project uuid,p_kind text,p_row jsonb,p_operation text,p_rule uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT lodge_private.grant_input_write_allowed(p_project,p_kind,p_row,p_operation)
        OR lodge_private.grant_input_source_approval(p_project,p_rule,p_kind,p_row) IS NOT NULL
$fn$;
REVOKE ALL ON FUNCTION lodge_private.grant_input_source_approval(uuid,uuid,text,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.grant_input_write_allowed(uuid,text,jsonb,text,uuid) FROM PUBLIC;
