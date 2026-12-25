CREATE TABLE IF NOT EXISTS public.ontology_studio_views (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    tenant_id uuid,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    branch_id uuid REFERENCES public.project_branches(id) ON DELETE CASCADE,
    settings_json jsonb NOT NULL DEFAULT '{}' CONSTRAINT ck_ontology_studio_view_object CHECK (jsonb_typeof(settings_json)='object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ontology_studio_view_scope ON public.ontology_studio_views
    (project_id,user_id,coalesce(branch_id,'00000000-0000-0000-0000-000000000000'::uuid));
ALTER TABLE public.ontology_studio_views ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ontology_studio_views FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS personal_studio_view ON public.ontology_studio_views;
CREATE POLICY personal_studio_view ON public.ontology_studio_views AS RESTRICTIVE FOR ALL
    USING ((SELECT public.lodge_has_access_principal())
        AND current_setting('lodge.principal_kind',true)='user'
        AND user_id::text=current_setting('lodge.principal_id',true)
        AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL
            OR tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid
            OR (tenant_id IS NULL AND (SELECT true FROM public.projects legacy
                WHERE legacy.id=ontology_studio_views.project_id
                AND legacy.tenant_id IS NULL LIMIT 1) IS TRUE))
        AND (SELECT true FROM public.projects p WHERE p.id=ontology_studio_views.project_id
            AND p.tenant_id IS NOT DISTINCT FROM ontology_studio_views.tenant_id LIMIT 1) IS TRUE
        AND (branch_id IS NULL OR (SELECT true FROM public.project_branches branch
            WHERE branch.id=ontology_studio_views.branch_id
            AND branch.project_id=ontology_studio_views.project_id
            AND branch.tenant_id IS NOT DISTINCT FROM ontology_studio_views.tenant_id
            AND branch.archived_at IS NULL AND branch.status='active' LIMIT 1) IS TRUE))
    WITH CHECK ((SELECT public.lodge_has_access_principal())
        AND current_setting('lodge.principal_kind',true)='user'
        AND user_id::text=current_setting('lodge.principal_id',true)
        AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL
            OR tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid
            OR (tenant_id IS NULL AND (SELECT true FROM public.projects legacy
                WHERE legacy.id=ontology_studio_views.project_id
                AND legacy.tenant_id IS NULL LIMIT 1) IS TRUE))
        AND (SELECT true FROM public.projects p WHERE p.id=ontology_studio_views.project_id
            AND p.tenant_id IS NOT DISTINCT FROM ontology_studio_views.tenant_id LIMIT 1) IS TRUE
        AND (branch_id IS NULL OR (SELECT true FROM public.project_branches branch
            WHERE branch.id=ontology_studio_views.branch_id
            AND branch.project_id=ontology_studio_views.project_id
            AND branch.tenant_id IS NOT DISTINCT FROM ontology_studio_views.tenant_id
            AND branch.archived_at IS NULL AND branch.status='active' LIMIT 1) IS TRUE));
DO $grants$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT SELECT,INSERT,UPDATE,DELETE ON public.ontology_studio_views TO lodge_app;
END IF; END $grants$;
