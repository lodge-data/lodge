-- Authority and exact analytics stay private; request JSON remains a work queue.
CREATE TABLE IF NOT EXISTS lodge_private.network_analysis_receipts (
    request_id uuid PRIMARY KEY,
    project_id uuid NOT NULL,
    projection_id uuid NOT NULL,
    tenant_id uuid,
    branch_id uuid,
    principal_kind text NOT NULL CHECK(principal_kind IN ('user','service_account','guest','public_app')),
    principal_id text NOT NULL,
    operation text NOT NULL CHECK(operation IN ('aggregate','embed','read')),
    embed boolean NOT NULL,
    identity text NOT NULL,
    request_digest text NOT NULL,
    generation uuid NOT NULL DEFAULT gen_random_uuid(),
    claimed boolean NOT NULL DEFAULT false,
    summary jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS lodge_private.network_analysis_metrics (
    request_id uuid NOT NULL REFERENCES lodge_private.network_analysis_receipts(request_id) ON DELETE CASCADE,
    entity_id uuid NOT NULL,
    degree bigint NOT NULL CHECK(degree>=0),
    in_degree bigint NOT NULL CHECK(in_degree>=0),
    out_degree bigint NOT NULL CHECK(out_degree>=0),
    pagerank double precision NOT NULL CHECK(pagerank>=0 AND pagerank<'Infinity'::float8),
    betweenness double precision NOT NULL CHECK(betweenness>=0 AND betweenness<'Infinity'::float8),
    community bigint NOT NULL,
    PRIMARY KEY(request_id,entity_id)
);
CREATE INDEX IF NOT EXISTS network_analysis_metric_communities ON lodge_private.network_analysis_metrics(request_id,community);
CREATE TABLE IF NOT EXISTS lodge_private.network_analysis_communities (
    request_id uuid NOT NULL REFERENCES lodge_private.network_analysis_receipts(request_id) ON DELETE CASCADE,
    community bigint NOT NULL,
    size bigint NOT NULL CHECK(size>0),
    PRIMARY KEY(request_id,community)
);
CREATE INDEX IF NOT EXISTS network_analysis_community_page ON lodge_private.network_analysis_communities(request_id,size DESC,community);
ALTER TABLE lodge_private.network_analysis_communities ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.network_analysis_communities FROM PUBLIC;
CREATE TABLE IF NOT EXISTS lodge_private.network_analysis_types (
    request_id uuid NOT NULL REFERENCES lodge_private.network_analysis_receipts(request_id) ON DELETE CASCADE,
    kind text NOT NULL CHECK(kind IN ('entity','relationship')),
    name text NOT NULL,
    size bigint NOT NULL CHECK(size>=0),
    PRIMARY KEY(request_id,kind,name)
);
CREATE INDEX IF NOT EXISTS network_analysis_type_page ON lodge_private.network_analysis_types(request_id,kind,size DESC,name);
ALTER TABLE lodge_private.network_analysis_types ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.network_analysis_types FROM PUBLIC;
ALTER TABLE lodge_private.network_analysis_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.network_analysis_metrics ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.network_analysis_receipts,lodge_private.network_analysis_metrics FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.network_analysis_actor_current(p_project uuid,p_kind text,p_actor text)
RETURNS boolean LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE tenant uuid;
BEGIN
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    IF NOT FOUND OR EXISTS(SELECT 1 FROM public.tenants t WHERE t.id=tenant
        AND (t.status<>'active' OR t.deleted_at IS NOT NULL)) THEN RETURN false; END IF;
    IF p_kind='user' THEN
        RETURN EXISTS(SELECT 1 FROM public.users u WHERE u.id::text=p_actor AND u.is_active
            AND (u.tenant_id IS NOT DISTINCT FROM tenant OR u.is_admin));
    ELSIF p_kind='service_account' THEN
        RETURN EXISTS(SELECT 1 FROM public.service_accounts a WHERE a.id::text=p_actor
            AND a.tenant_id IS NOT DISTINCT FROM tenant AND a.deactivated_at IS NULL);
    ELSIF p_kind='guest' AND p_actor LIKE 'embed:%' THEN
        RETURN EXISTS(SELECT 1 FROM public.asset_embed_tokens token
            JOIN public.published_datasets publication ON publication.id=token.asset_id
            JOIN public.network_workspaces workspace ON workspace.id=publication.source_id
            WHERE 'embed:'||token.id::text=p_actor AND token.tenant_id IS NOT DISTINCT FROM tenant
              AND token.revoked_at IS NULL AND (token.expires_at IS NULL OR token.expires_at>clock_timestamp())
              AND (token.max_views IS NULL OR token.view_count<token.max_views)
              AND token.asset_kind='published_dataset' AND token.content_mode='interactive_network'
              AND publication.project_id=p_project AND publication.tenant_id IS NOT DISTINCT FROM tenant
              AND publication.source_type='network' AND publication.payload->>'source_kind'='entities'
              AND workspace.project_id=p_project AND workspace.tenant_id IS NOT DISTINCT FROM tenant
              AND workspace.source_type='entities');
    ELSIF p_kind='guest' THEN
        RETURN EXISTS(SELECT 1 FROM public.guests g WHERE g.id::text=p_actor
            AND g.tenant_id IS NOT DISTINCT FROM tenant AND g.status='active');
    ELSIF p_kind='public_app' THEN
        RETURN EXISTS(SELECT 1 FROM public.public_app_publications p
            JOIN public.public_app_access_policies a ON a.app_workspace_id=p.app_workspace_id
            WHERE 'public-app:'||p.id::text=p_actor AND p.project_id=p_project
              AND p.tenant_id IS NOT DISTINCT FROM tenant AND p.revoked_at IS NULL AND a.mode='link'
              AND a.project_id=p_project AND a.tenant_id IS NOT DISTINCT FROM tenant);
    END IF;
    RETURN false;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_analysis_actor_current(uuid,text,text) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS lodge_private.network_analysis_changes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id uuid NOT NULL,
    xact_id bigint NOT NULL DEFAULT (pg_current_xact_id()::text)::bigint,
    UNIQUE(project_id,xact_id)
);
ALTER TABLE lodge_private.network_analysis_changes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.network_analysis_changes FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.compact_network_analysis_changes(p_project uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF (SELECT count(*) FROM (SELECT 1 FROM lodge_private.network_analysis_changes
        WHERE project_id=p_project LIMIT 1025) bounded)>1024
        AND pg_try_advisory_xact_lock(hashtextextended(p_project::text,1974)) THEN
        DELETE FROM lodge_private.network_analysis_changes WHERE project_id=p_project;
        INSERT INTO lodge_private.network_analysis_changes(project_id) VALUES(p_project);
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.compact_network_analysis_changes(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.network_analysis_identity(p_projection uuid,p_kind text,p_actor text,p_operation text,p_embed boolean)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE project uuid; result text;
BEGIN
    SELECT project_id INTO project FROM public.network_graph_projections WHERE id=p_projection;
    IF project IS NULL OR p_operation NOT IN ('aggregate','embed','read')
        OR NOT lodge_private.network_analysis_actor_current(project,p_kind,p_actor) THEN RETURN NULL; END IF;
    PERFORM lodge_private.compact_network_analysis_changes(project);
    SELECT encode(public.digest(convert_to(jsonb_build_array('viewer-analysis-v1',p.id,p.project_id,
        p.tenant_id,p.project_branch_id,p.graph_signature,p.node_count,p.edge_count,
        p_kind,p_actor,p_operation,p_embed,coalesce(v.top,0),coalesce(v.changes,0))::text,'UTF8'),'sha256'),'hex')
        INTO result
    FROM public.network_graph_projections p
    CROSS JOIN LATERAL (SELECT max(id) top,count(*) changes FROM lodge_private.network_analysis_changes
        WHERE project_id=p.project_id) v WHERE p.id=p_projection;
    RETURN result;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_analysis_identity(uuid,text,text,text,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_network_analysis_identity(p_projection uuid,p_operation text,p_embed boolean)
RETURNS text LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT lodge_private.network_analysis_identity(p.id,current_setting('lodge.principal_kind',true),
        current_setting('lodge.principal_id',true),p_operation,p_embed)
    FROM public.network_graph_projections p WHERE p.id=p_projection
      AND p.tenant_id IS NOT DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')::uuid
$fn$;
REVOKE ALL ON FUNCTION lodge_network_analysis_identity(uuid,text,boolean) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.network_analysis_request_digest(p_id uuid)
RETURNS text LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(convert_to(jsonb_build_array(r.id,r.project_id,r.tenant_id,
        r.project_branch_id,r.projection_id,r.projection_signature,r.dedupe_key,r.scope_key,
        r.request_kind,r.token_id,r.variant,r.include_labels,r.color_property,r.space,
        r.max_nodes,r.max_edges,r.bbox_json,r.filters_json)::text,'UTF8'),'sha256'),'hex')
    FROM public.network_graph_artifact_requests r WHERE r.id=p_id
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_analysis_request_digest(uuid) FROM PUBLIC;
