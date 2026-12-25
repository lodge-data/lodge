ALTER TABLE public.access_keys ADD COLUMN sealed boolean NOT NULL DEFAULT false;

CREATE FUNCTION lodge_private.guard_sealed_key() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF (TG_OP='UPDATE' AND NEW.sealed IS DISTINCT FROM OLD.sealed)
       OR (NEW.sealed AND NOT EXISTS(SELECT 1 FROM public.access_dimensions
           WHERE id=NEW.dimension_id AND kind='marking')) THEN
        RAISE EXCEPTION 'Sealed mode is fixed when a marking is created' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_sealed_key_mode BEFORE INSERT OR UPDATE ON public.access_keys
FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_sealed_key();

CREATE TABLE lodge_private.sealed_requirements (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    target_kind text NOT NULL CHECK(lodge_private.access_asset_table(target_kind) IS NOT NULL),
    target_id uuid NOT NULL,
    operation text NOT NULL CHECK(operation IN ('read','write','export','embed','agent','aggregate')),
    property_name text NOT NULL DEFAULT '',
    key_id uuid NOT NULL REFERENCES public.access_keys(id),
    tuple_id uuid NOT NULL,
    version bigint NOT NULL DEFAULT 1,
    nonce bytea NOT NULL DEFAULT public.gen_random_bytes(32),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    removed_at timestamptz,
    removal_work_id uuid,
    FOREIGN KEY(tuple_id,project_id) REFERENCES public.access_tuples(id,project_id)
);
CREATE UNIQUE INDEX ux_sealed_requirement_active ON lodge_private.sealed_requirements
    (project_id,target_kind,target_id,operation,property_name,key_id) WHERE removed_at IS NULL;
CREATE INDEX ix_sealed_requirement_kind ON lodge_private.sealed_requirements(target_kind,project_id,target_id)
    WHERE removed_at IS NULL;
CREATE TABLE lodge_private.sealed_removal_approvals (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    floor_id uuid NOT NULL REFERENCES lodge_private.sealed_requirements(id) ON DELETE CASCADE,
    actor_id uuid NOT NULL,
    version bigint NOT NULL,
    evidence_digest text NOT NULL,
    reason text NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 4000),
    approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    withdrawn_at timestamptz
);
CREATE UNIQUE INDEX ux_sealed_approval_person ON lodge_private.sealed_removal_approvals
    (floor_id,version,evidence_digest,actor_id) WHERE withdrawn_at IS NULL;
ALTER TABLE lodge_private.sealed_requirements ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.sealed_removal_approvals ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.sealed_requirements,lodge_private.sealed_removal_approvals FROM PUBLIC;

CREATE FUNCTION lodge_private.sealed_requirement_digest(p_floor uuid) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.hmac(convert_to(jsonb_build_array(s.id,s.project_id,s.target_kind,s.target_id,
        s.operation,s.property_name,s.key_id,s.version,k.name,k.value,d.name)::text,'UTF8'),
        s.nonce,'sha256'),'hex')
    FROM lodge_private.sealed_requirements s JOIN public.access_keys k ON k.id=s.key_id
    JOIN public.access_dimensions d ON d.id=k.dimension_id WHERE s.id=p_floor
$fn$;

-- Every trusted contribution writer captures the seal in its own independent
-- source. Withdrawing that writer's rule cannot withdraw this decision.
CREATE FUNCTION lodge_private.capture_sealed_requirement() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE marking uuid; floor uuid; required uuid; operation text; property_name text;
BEGIN
    operation:=CASE WHEN TG_TABLE_NAME='operation_rule_contributions' THEN to_jsonb(NEW)->>'operation' ELSE 'read' END;
    property_name:=CASE WHEN TG_TABLE_NAME='access_requirement_contributions' THEN '' ELSE NEW.property_name END;
    FOR marking IN SELECT k.id FROM public.access_tuples t JOIN public.access_keys k ON k.id=ANY(t.markings)
        WHERE t.id=NEW.tuple_id AND t.project_id=NEW.project_id AND k.sealed AND k.project_id=NEW.project_id
    LOOP
        floor:=NULL;
        required:=public.lodge_intern_access_tuple(NEW.project_id,'[]'::jsonb,ARRAY[marking]);
        INSERT INTO lodge_private.sealed_requirements(project_id,target_kind,target_id,operation,property_name,key_id,tuple_id)
        VALUES(NEW.project_id,NEW.target_kind,NEW.target_id,operation,property_name,marking,required)
        ON CONFLICT DO NOTHING RETURNING id INTO floor;
        IF floor IS NULL THEN CONTINUE; END IF;
        IF operation<>'read' THEN
            INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,operation,
                property_name,source_kind,source_id,tuple_id)
            VALUES(NEW.project_id,NEW.target_kind,NEW.target_id,operation,property_name,'steward',floor,required);
        ELSIF property_name<>'' THEN
            INSERT INTO lodge_private.property_rule_contributions(project_id,target_kind,target_id,property_name,rule_id,tuple_id)
            VALUES(NEW.project_id,NEW.target_kind,NEW.target_id,property_name,floor,required);
        ELSE
            INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,source_kind,source_id,tuple_id)
            SELECT tenant_id,id,NEW.target_kind,NEW.target_id,'direct',floor,required FROM public.projects WHERE id=NEW.project_id;
        END IF;
    END LOOP;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.guard_sealed_projection() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source uuid;
BEGIN
    source:=coalesce((to_jsonb(OLD)->>'rule_id')::uuid,(to_jsonb(OLD)->>'source_id')::uuid);
    IF EXISTS(SELECT 1 FROM lodge_private.sealed_requirements WHERE id=source AND removed_at IS NULL)
       AND EXISTS(SELECT 1 FROM public.projects WHERE id=OLD.project_id) THEN
        RAISE EXCEPTION 'Two current authenticated approvals are required to remove a seal' USING ERRCODE='42501';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END
$fn$;

CREATE FUNCTION lodge_private.clock_sealed_content() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed text; identifiers uuid[]; target record; source_table text:=lodge_private.access_asset_table(TG_ARGV[0]);
    selected text;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM lodge_private.sealed_requirements WHERE target_kind=TG_ARGV[0] AND removed_at IS NULL) THEN
        RETURN NULL;
    END IF;
    -- Filter transition rows by the small active-seal index before constructing
    -- JSON. An unrelated bulk import must not serialize every payload merely
    -- because another record of this kind has a seal.
    selected:=format('EXISTS(SELECT 1 FROM lodge_private.sealed_requirements s WHERE s.removed_at IS NULL '
        'AND s.target_kind=%L AND s.project_id=r.project_id AND (s.target_id=r.id OR EXISTS('
        'SELECT 1 FROM lodge_private.asset_access_instances i WHERE i.project_id=s.project_id '
        'AND i.asset_kind=s.target_kind AND i.logical_asset_id=s.target_id AND i.asset_id=r.id)))',TG_ARGV[0]);
    IF TG_ARGV[1]<>'id' THEN
        selected:=format('EXISTS(SELECT 1 FROM public.%I parent JOIN lodge_private.sealed_requirements s '
            'ON s.project_id=parent.project_id AND s.target_kind=%L AND s.removed_at IS NULL '
            'AND s.target_id=coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances '
            'WHERE project_id=parent.project_id AND asset_kind=%L AND asset_id=parent.id),parent.id) '
            'WHERE parent.id=r.%I)',source_table,TG_ARGV[0],TG_ARGV[0],TG_ARGV[1]);
    END IF;
    -- No content is returned or retained here. Ignore projection-only writes.
    IF TG_OP='INSERT' THEN
        changed:='SELECT to_jsonb(r) AS body FROM new_content r WHERE '||selected;
    ELSIF TG_OP='DELETE' THEN
        changed:='SELECT to_jsonb(r) AS body FROM old_content r WHERE '||selected;
    ELSE
        changed:='SELECT body FROM (SELECT to_jsonb(r)-ARRAY[''updated_at'',''own_access_tuple_id'',''access_tuple_id''] AS body FROM old_content r WHERE '||selected||
            ' EXCEPT SELECT to_jsonb(r)-ARRAY[''updated_at'',''own_access_tuple_id'',''access_tuple_id''] FROM new_content r WHERE '||selected||') a '
            'UNION SELECT body FROM (SELECT to_jsonb(r)-ARRAY[''updated_at'',''own_access_tuple_id'',''access_tuple_id''] AS body FROM new_content r WHERE '||selected||
            ' EXCEPT SELECT to_jsonb(r)-ARRAY[''updated_at'',''own_access_tuple_id'',''access_tuple_id''] FROM old_content r WHERE '||selected||') b';
    END IF;
    EXECUTE 'SELECT array_agg(DISTINCT (body->>$1)::uuid) FROM ('||changed||') changed WHERE body->>$1 IS NOT NULL'
        INTO identifiers USING TG_ARGV[1];
    IF identifiers IS NULL THEN RETURN NULL; END IF;
    IF TG_ARGV[1]='id' THEN
        -- The deleted physical record may already be absent. Its retained family
        -- index still names the logical target whose approvals must be invalidated.
        EXECUTE 'UPDATE lodge_private.sealed_requirements s SET version=version+1 WHERE s.removed_at IS NULL '
            'AND s.target_kind=$1 AND EXISTS(SELECT 1 FROM ('||changed||') changed WHERE '
            '(body->>''project_id'')::uuid=s.project_id AND ((body->>''id'')::uuid=s.target_id OR EXISTS('
            'SELECT 1 FROM lodge_private.asset_access_instances i WHERE i.project_id=s.project_id '
            'AND i.asset_kind=s.target_kind AND i.logical_asset_id=s.target_id AND i.asset_id=(body->>''id'')::uuid)))'
            USING TG_ARGV[0];
    ELSE
        FOR target IN EXECUTE format('SELECT project_id,id FROM public.%I WHERE id=ANY($1)',source_table) USING identifiers LOOP
            UPDATE lodge_private.sealed_requirements s SET version=version+1
            WHERE s.removed_at IS NULL AND s.project_id=target.project_id AND s.target_kind=TG_ARGV[0]
                AND s.target_id=coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
                    WHERE project_id=target.project_id AND asset_kind=TG_ARGV[0] AND asset_id=target.id),target.id);
        END LOOP;
    END IF;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.restore_live_seal() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF EXISTS(SELECT 1 FROM lodge_private.sealed_requirements WHERE project_id=NEW.project_id
        AND target_kind=TG_ARGV[0] AND target_id=NEW.id AND removed_at IS NULL) THEN
        PERFORM public.lodge_recompute_access_requirement(NEW.project_id,TG_ARGV[0],NEW.id);
        IF TG_ARGV[0] IN ('entity','relationship','datatable') THEN
            PERFORM lodge_private.refresh_property_projection(NEW.project_id,TG_ARGV[0],NEW.id);
        END IF;
    END IF;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
