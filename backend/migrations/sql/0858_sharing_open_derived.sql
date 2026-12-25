-- Opening an item gives its viewing key to the item's new audience.
--
-- A restricted item's requirement is its own sharing key. Whatever was made
-- from the item while it was restricted carries that requirement too: a
-- pipeline output's snapshot receipt, a copy, a derived record. Opening the
-- item used to withdraw every holder of the key, so the item opened and all of
-- those outputs closed to everyone, the owner included. Now an opened item
-- keeps one managed rule, 'sharing:<source>:project', that gives its key to
-- everyone who can read the project. Outputs follow the source's audience: they
-- open with it, and they close again when the item is restricted, because a
-- restriction replaces every managed rule of its source.
--
-- The rule never reaches further than the item itself. It exists only while
-- the item is unrestricted and its folder chain carries no requirement, or the
-- only requirement is Former members, whose audience is the project's
-- administrators. An item in any other restricted folder keeps its key with no
-- holder, so what was made from it stays closed. Every placement or folder
-- change re-decides the rule.

-- The managed_for of a source's opened rule. Executed without bind parameters
-- (see the migration), so the literal can be written whole.
CREATE FUNCTION lodge_private.sharing_open_managed_for(p_source uuid)
RETURNS text LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $fn$
    SELECT 'sharing:' || p_source::text || ':project'
$fn$;

-- Who an unrestricted item's viewing key may admit, from the requirement of
-- the folder it is placed in, which already includes every folder above it:
-- 'project.read' with no folder requirement, 'project.member.manage' when the
-- requirement is exactly Former members', and NULL for any other.
CREATE FUNCTION lodge_private.sharing_open_class(p_project uuid, p_folder_tuple uuid)
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT CASE
        WHEN p_folder_tuple IS NULL THEN 'project.read'
        WHEN p_folder_tuple = (
            SELECT m.own_access_tuple_id FROM public.asset_folders m
            WHERE m.project_id = p_project AND m.kind = 'former_members'
        ) THEN 'project.member.manage'
    END
$fn$;

-- The class of the folder an item is placed in. An item without a live
-- placement has no folder requirement.
CREATE FUNCTION lodge_private.sharing_open_capability(p_project uuid, p_kind text, p_logical uuid)
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT lodge_private.sharing_open_class(p_project, (
        SELECT f.own_access_tuple_id FROM public.asset_folder_placements p
        JOIN public.asset_folders f ON f.id = p.folder_id
        WHERE p.project_id = p_project AND p.asset_kind = p_kind
          AND p.logical_asset_id = p_logical AND p.purged_at IS NULL))
$fn$;

-- The only shape an opened rule takes, and the one list of audiences it may
-- name. Anything else is refused here, so callers and the guard need no list.
CREATE FUNCTION lodge_private.sharing_open_definition(p_dimension uuid, p_capability text)
RETURNS jsonb LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $fn$
BEGIN
    IF p_capability IS NULL OR p_capability NOT IN ('project.read', 'project.member.manage') THEN
        RAISE EXCEPTION 'An opened item admits project readers or administrators'
            USING ERRCODE = '23514';
    END IF;
    RETURN jsonb_build_object('kind', 'grant',
        'selector', jsonb_build_object('source', 'capability', 'required_capability', p_capability),
        'scopes', jsonb_build_array(jsonb_build_object(
            'dimension_id', p_dimension,
            'values', jsonb_build_object('source', 'constant',
                                         'values', jsonb_build_array('admitted')))),
        'clearances', '[]'::jsonb);
END
$fn$;

-- Whether an item could have a viewing key at all, from two index lookups and
-- no asset registration: its sharing dimension's name, or any legacy audience
-- policy of its kind in the project. Most items were never shared, and every
-- placement change asks this first.
CREATE FUNCTION lodge_private.sharing_has_key(p_project uuid, p_kind text, p_logical uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.access_dimension_names n
        WHERE n.project_id = p_project
          AND n.name = 'sharing_' || substr(encode(public.digest(
              p_project::text || ':' || p_kind || ':' || coalesce((
                  SELECT i.logical_asset_id FROM lodge_private.asset_access_instances i
                  WHERE i.project_id = p_project AND i.asset_kind = p_kind
                    AND i.asset_id = p_logical), p_logical)::text,
              'sha256'), 'hex'), 1, 32)
    ) OR EXISTS (
        SELECT 1 FROM lodge_private.access_retirement_sources a
        WHERE a.project_id = p_project AND a.source_kind = 'audience_policy'
          AND a.source_snapshot->>'asset_kind' = p_kind
    )
$fn$;

-- The opened item's rule. Its grants are written by the caller's job: the Share
-- dialog's sharing_apply, or a full principal refresh for moves and the backfill.
CREATE FUNCTION lodge_private.open_sharing_key(
    p_project uuid, p_source uuid, p_dimension uuid, p_capability text, p_actor uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF p_dimension IS NULL THEN
        RETURN;
    END IF;
    INSERT INTO public.access_rules(tenant_id, project_id, kind, name, definition, managed_for,
                                    created_by, updated_by)
    SELECT p.tenant_id, p.id, 'grant',
           CASE p_capability WHEN 'project.read' THEN 'Open to everyone in the project'
                ELSE 'Open to project administrators' END,
           lodge_private.sharing_open_definition(p_dimension, p_capability),
           lodge_private.sharing_open_managed_for(p_source), p_actor, p_actor
    FROM public.projects p WHERE p.id = p_project
    ON CONFLICT (project_id, managed_for) DO NOTHING;
END
$fn$;

-- A managed rule's grants go with it, in the same statement order every
-- sharing path uses.
CREATE FUNCTION lodge_private.sharing_withdraw_rule(p_project uuid, p_rule uuid)
RETURNS void LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    DELETE FROM public.access_principal_grants WHERE project_id = p_project AND source_id = p_rule;
    DELETE FROM public.access_rules WHERE project_id = p_project AND id = p_rule;
$fn$;

-- Make an item's opened rule match the audience its folder admits
-- (p_capability, NULL for none). A restricted item never has one. Withdrawing
-- writes no grants. Returns the source when a rule was written, which the
-- caller then applies with sharing_apply_opened.
CREATE FUNCTION lodge_private.sharing_reconcile_open(
    p_project uuid, p_kind text, p_asset uuid, p_capability text, p_actor uuid
) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    wanted jsonb;
    current record;
BEGIN
    SELECT * INTO source FROM lodge_private.sharing_source(p_project, p_kind, p_asset);
    IF source.dimension_id IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    IF p_capability IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.access_requirement_contributions c
        WHERE c.project_id = p_project AND c.target_kind = p_kind
          AND c.target_id = source.logical_id AND c.source_kind = 'direct'
          AND c.source_id = source.source_id
    ) THEN
        wanted := lodge_private.sharing_open_definition(source.dimension_id, p_capability);
    END IF;
    SELECT r.id, r.definition INTO current FROM public.access_rules r
    WHERE r.project_id = p_project
      AND r.managed_for = lodge_private.sharing_open_managed_for(source.source_id);
    IF current.definition IS NOT DISTINCT FROM wanted THEN
        RETURN NULL;
    END IF;
    IF current.id IS NOT NULL THEN
        PERFORM lodge_private.sharing_withdraw_rule(p_project, current.id);
    END IF;
    IF wanted IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM lodge_private.open_sharing_key(p_project, source.source_id, source.dimension_id,
                                           p_capability, p_actor);
    RETURN source.source_id;
END
$fn$;

-- Apply newly opened rules. rule_apply would refresh every principal against
-- every rule once per rule, so one queued full principal refresh per project
-- serves them all and supersedes their items' pending sharing jobs.
CREATE FUNCTION lodge_private.sharing_apply_opened(p_project uuid, p_sources uuid[])
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF coalesce(cardinality(p_sources), 0) = 0 THEN
        RETURN;
    END IF;
    UPDATE public.access_work
    SET status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE 'cancelling' END,
        finished_at = CASE WHEN status = 'queued' THEN now() ELSE NULL END
    WHERE project_id = p_project AND kind = 'sharing_apply'
      AND status IN ('queued', 'running')
      AND payload->>'sharing_source' = ANY (p_sources::text[]);
    INSERT INTO public.access_work(tenant_id, project_id, kind)
    SELECT p.tenant_id, p.id, 'principal' FROM public.projects p WHERE p.id = p_project
    ON CONFLICT DO NOTHING;
END
$fn$;

-- An item moving to another folder re-decides its opened rule. This is the one
-- caller for a placement change, including leaving or entering My files, which
-- the owner trigger (named to run first) has already applied.
CREATE FUNCTION lodge_private.placement_sharing_open() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NOT lodge_private.sharing_has_key(NEW.project_id, NEW.asset_kind, NEW.logical_asset_id) THEN
        RETURN NULL;
    END IF;
    PERFORM lodge_private.sharing_apply_opened(NEW.project_id, array_remove(ARRAY[
        lodge_private.sharing_reconcile_open(NEW.project_id, NEW.asset_kind, NEW.logical_asset_id,
            lodge_private.sharing_open_class(NEW.project_id, (
                SELECT f.own_access_tuple_id FROM public.asset_folders f WHERE f.id = NEW.folder_id)),
            lodge_private.library_actor())], NULL));
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_placement_sharing_open AFTER UPDATE OF folder_id ON public.asset_folder_placements
FOR EACH ROW WHEN (OLD.folder_id IS DISTINCT FROM NEW.folder_id)
EXECUTE FUNCTION lodge_private.placement_sharing_open();

-- A folder whose audience class changes (restricted, opened, moved, or moved
-- into or out of Former members) re-decides the opened rule of every item in
-- it, as does a folder entering or leaving My files, whose owner trigger (named
-- to run first) has just opened or restricted its items. Moving a folder
-- updates each folder below it, so each re-decides its own items.
CREATE FUNCTION lodge_private.folder_sharing_open() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    capability text := lodge_private.sharing_open_class(NEW.project_id, NEW.own_access_tuple_id);
    actor uuid := lodge_private.library_actor();
    item record;
    opened uuid;
    sources uuid[] := '{}';
BEGIN
    IF OLD.owner_user_id IS NOT DISTINCT FROM NEW.owner_user_id
       AND lodge_private.sharing_open_class(NEW.project_id, OLD.own_access_tuple_id)
           IS NOT DISTINCT FROM capability THEN
        RETURN NULL;
    END IF;
    FOR item IN
        SELECT p.asset_kind, p.logical_asset_id FROM public.asset_folder_placements p
        WHERE p.folder_id = NEW.id AND p.purged_at IS NULL
    LOOP
        IF lodge_private.sharing_has_key(NEW.project_id, item.asset_kind, item.logical_asset_id) THEN
            opened := lodge_private.sharing_reconcile_open(NEW.project_id, item.asset_kind,
                item.logical_asset_id, capability, actor);
            IF opened IS NOT NULL THEN
                sources := sources || opened;
            END IF;
        END IF;
    END LOOP;
    PERFORM lodge_private.sharing_apply_opened(NEW.project_id, sources);
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_folder_sharing_open AFTER UPDATE ON public.asset_folders
FOR EACH ROW WHEN (OLD.own_access_tuple_id IS DISTINCT FROM NEW.own_access_tuple_id
                   OR OLD.owner_user_id IS DISTINCT FROM NEW.owner_user_id)
EXECUTE FUNCTION lodge_private.folder_sharing_open();

-- Recipient rules are recognized by their dimension. An editor rule names its
-- item's editor dimension and ends its managed_for with an edit marker, so a
-- viewer grant can never be relabelled into an editor grant or the reverse. An
-- opened item's rule is exactly the project-audience grant of its viewing key.
CREATE OR REPLACE FUNCTION lodge_private.sharing_rule_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    scope jsonb;
    dimension public.access_dimensions%ROWTYPE;
    source text;
BEGIN
    IF NEW.kind <> 'grant' THEN
        RETURN NEW;
    END IF;
    FOR scope IN SELECT value FROM jsonb_array_elements(coalesce(NEW.definition->'scopes', '[]'::jsonb)) LOOP
        SELECT * INTO dimension FROM public.access_dimensions
        WHERE id = (scope->>'dimension_id')::uuid
          AND public.lodge_access_dimension_in_project(id, NEW.project_id);
        IF NOT FOUND THEN
            CONTINUE;
        END IF;
        source := NULL;
        IF public.lodge_access_local_key(dimension.key) LIKE 'sharing\_edit\_%' THEN
            source := substr(public.lodge_access_local_key(dimension.key), 14);
        ELSIF public.lodge_access_local_key(dimension.key) LIKE 'sharing\_%' THEN
            source := substr(public.lodge_access_local_key(dimension.key), 9);
        ELSE
            SELECT replace(a.policy_id::text, '-', '') INTO source
            FROM lodge_private.access_retirement_sources a
            WHERE a.project_id = NEW.project_id AND a.source_kind = 'audience_policy'
              AND a.dimension_id = dimension.id
            LIMIT 1;
        END IF;
        IF source IS NULL THEN
            CONTINUE;
        END IF;
        IF NEW.managed_for IS NULL
           OR split_part(NEW.managed_for, ':', 1) NOT IN ('sharing', 'audience')
           OR replace(split_part(NEW.managed_for, ':', 2), '-', '') <> source
           OR coalesce(scope->>'whole_dimension', 'false') <> 'false'
           -- Editor rules grant only their item's editor dimension, and say so.
           OR (split_part(NEW.managed_for, ':', 1) = 'sharing'
               AND split_part(NEW.managed_for, ':', 5) IS DISTINCT FROM
                   CASE WHEN public.lodge_access_local_key(dimension.key) LIKE 'sharing\_edit\_%' THEN 'edit' ELSE '' END)
           -- A recipient rule names exactly the principal its key records.
           OR (split_part(NEW.managed_for, ':', 1) = 'sharing'
               AND split_part(NEW.managed_for, ':', 3) <> 'project' AND (
               split_part(NEW.managed_for, ':', 4) IS DISTINCT FROM coalesce(
                   NEW.definition#>>'{selector,principal_id}',
                   NEW.definition#>>'{selector,selector_id}')
               OR split_part(NEW.managed_for, ':', 3) IS DISTINCT FROM CASE
                   WHEN NEW.definition#>>'{selector,source}' = 'direct'
                   THEN NEW.definition#>>'{selector,principal_kind}'
                   ELSE NEW.definition#>>'{selector,source}' END))
           -- An opened item's rule gives only its viewing key to a project audience.
           OR (split_part(NEW.managed_for, ':', 1) = 'sharing'
               AND split_part(NEW.managed_for, ':', 3) = 'project' AND (
               NEW.managed_for IS DISTINCT FROM lodge_private.sharing_open_managed_for(
                   split_part(NEW.managed_for, ':', 2)::uuid)
               OR NEW.definition IS DISTINCT FROM lodge_private.sharing_open_definition(
                   dimension.id, NEW.definition#>>'{selector,required_capability}'))) THEN
            RAISE EXCEPTION 'Sharing recipients are managed from the item''s Share dialog'
                USING ERRCODE = '42501';
        END IF;
    END LOOP;
    RETURN NEW;
END
$fn$;

-- Saving general access. An unrestricted decision keeps or writes its item's
-- opened rule; a restricted one replaces it with named recipients.
CREATE OR REPLACE FUNCTION lodge_update_asset_sharing(p_project uuid,p_kind text,p_asset uuid,p_revision text,
    p_general_access text,p_recipients jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source record; recipient jsonb; tenant uuid; requirement uuid; edit_requirement uuid; rule uuid;
    job uuid; edit_dimension uuid; edit_key uuid; restricted boolean; edit_restricted boolean;
    actor uuid:=nullif(current_setting('lodge.principal_id',true),'')::uuid; selector jsonb;
    arguments text:=encode(public.digest(jsonb_build_object('general_access',p_general_access,
        'recipients',p_recipients)::text,'sha256'),'hex'); current_rule record; rule_dimension uuid; rule_values jsonb;
    open_capability text; open_definition jsonb;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    PERFORM lodge_private.sharing_admit(p_project,p_kind,p_asset,'sharing.write',
        p_kind||':'||p_asset::text||':'||p_revision||':'||arguments);
    IF p_general_access IS NULL OR p_general_access NOT IN ('restricted','project_view','project_edit') THEN
        RAISE EXCEPTION 'Choose who can open this item' USING ERRCODE='23514';
    END IF;
    restricted:=p_general_access='restricted';
    edit_restricted:=p_general_access IN ('restricted','project_view');
    IF jsonb_typeof(p_recipients) IS DISTINCT FROM 'array' OR jsonb_array_length(p_recipients)>500 THEN
        RAISE EXCEPTION 'Choose at most 500 recipients' USING ERRCODE='23514';
    END IF;
    IF p_general_access='project_edit' AND jsonb_array_length(p_recipients)>0 THEN
        RAISE EXCEPTION 'Everyone with project access can already edit; remove the named people'
            USING ERRCODE='23514';
    END IF;
    IF p_revision IS DISTINCT FROM lodge_private.sharing_revision(p_project,p_kind,p_asset) THEN
        RAISE EXCEPTION 'Sharing changed; reload before saving' USING ERRCODE='23514';
    END IF;
    FOR recipient IN SELECT value FROM jsonb_array_elements(p_recipients) LOOP
        IF jsonb_typeof(recipient) IS DISTINCT FROM 'object'
          OR (SELECT count(*) FROM jsonb_object_keys(recipient))<>3
          OR NOT recipient ?& ARRAY['principal_kind','principal_id','role']
          OR recipient->>'role' NOT IN ('viewer','editor') THEN
            RAISE EXCEPTION 'Each recipient needs a person, group or role and viewer or editor access'
                USING ERRCODE='23514';
        END IF;
        IF p_general_access='project_view' AND recipient->>'role'<>'editor' THEN
            RAISE EXCEPTION 'Everyone with project access can already view; name only editors'
                USING ERRCODE='23514';
        END IF;
        IF NOT coalesce(lodge_private.sharing_principal_current(p_project,
            recipient->>'principal_kind',(recipient->>'principal_id')::uuid),false) THEN
            RAISE EXCEPTION 'Recipient is not active in this project organization' USING ERRCODE='42501';
        END IF;
    END LOOP;
    IF (SELECT count(*) FROM (SELECT DISTINCT value->>'principal_kind',value->>'principal_id'
        FROM jsonb_array_elements(p_recipients)) d)<>jsonb_array_length(p_recipients) THEN
        RAISE EXCEPTION 'Name each recipient once' USING ERRCODE='23514';
    END IF;
    SELECT * INTO source FROM lodge_private.sharing_source(p_project,p_kind,p_asset);
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    SELECT e.dimension_id,e.key_id INTO edit_dimension,edit_key
    FROM lodge_private.sharing_edit_dimension(p_project,source.source_id) e;
    IF source.dimension_id IS NULL AND edit_dimension IS NULL AND NOT edit_restricted THEN
        RETURN lodge_private.sharing_state(p_project,p_kind,p_asset);
    END IF;
    IF source.dimension_id IS NULL AND restricted THEN
        source.dimension_id:=gen_random_uuid(); source.key_id:=gen_random_uuid();
        INSERT INTO public.access_dimensions(id,tenant_id,project_id,kind,key,name)
        VALUES(source.dimension_id,tenant,p_project,'scope','sharing_'||replace(source.source_id::text,'-',''),
            'Shared recipients');
        INSERT INTO public.access_keys(id,tenant_id,project_id,dimension_id,value,name)
        VALUES(source.key_id,tenant,p_project,source.dimension_id,'admitted','Shared recipient');
    END IF;
    IF edit_dimension IS NULL AND edit_restricted THEN
        edit_dimension:=gen_random_uuid(); edit_key:=gen_random_uuid();
        INSERT INTO public.access_dimensions(id,tenant_id,project_id,kind,key,name)
        VALUES(edit_dimension,tenant,p_project,'scope','sharing_edit_'||replace(source.source_id::text,'-',''),
            'Item editors');
        INSERT INTO public.access_keys(id,tenant_id,project_id,dimension_id,value,name)
        VALUES(edit_key,tenant,p_project,edit_dimension,'editor','Item editor');
    END IF;
    IF NOT restricted AND source.dimension_id IS NOT NULL THEN
        open_capability:=lodge_private.sharing_open_capability(p_project,p_kind,source.logical_id);
        -- An item in a restricted folder keeps its key unheld: never broader than the item.
        IF open_capability IS NOT NULL THEN
            open_definition:=lodge_private.sharing_open_definition(source.dimension_id,open_capability);
        END IF;
    END IF;
    IF EXISTS(SELECT 1 FROM public.access_requirement_contributions c
      JOIN public.access_tuples t ON t.id=c.tuple_id
      WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=source.logical_id
        AND c.source_kind='direct' AND c.source_id=source.source_id
        AND (t.markings<>'{}'::uuid[] OR t.scope_requirements IS DISTINCT FROM
          jsonb_build_array(jsonb_build_object('dimension_id',source.dimension_id,
            'acceptable_keys',jsonb_build_array(source.key_id)))))
      OR EXISTS(SELECT 1 FROM lodge_private.operation_rule_contributions c
      JOIN public.access_tuples t ON t.id=c.tuple_id
      WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=source.logical_id
        AND c.source_kind='direct' AND c.source_id=source.source_id
        AND (c.operation<>'write' OR c.property_name<>'' OR t.markings<>'{}'::uuid[]
          OR t.scope_requirements IS DISTINCT FROM jsonb_build_array(jsonb_build_object(
            'dimension_id',edit_dimension,'acceptable_keys',jsonb_build_array(edit_key))))) THEN
        RAISE EXCEPTION 'The sharing source contains another requirement; review it first' USING ERRCODE='23514';
    END IF;
    FOR current_rule IN SELECT * FROM lodge_private.sharing_rules(p_project,source.source_id) LOOP
        rule_dimension:=(current_rule.definition#>>'{scopes,0,dimension_id}')::uuid;
        rule_values:=CASE WHEN rule_dimension=edit_dimension THEN '["editor"]'::jsonb
            ELSE '["admitted"]'::jsonb END;
        IF jsonb_array_length(current_rule.definition->'scopes') IS DISTINCT FROM 1
          OR rule_dimension IS NULL
          OR (rule_dimension IS DISTINCT FROM source.dimension_id AND rule_dimension IS DISTINCT FROM edit_dimension)
          OR current_rule.definition#>>'{scopes,0,values,source}' IS DISTINCT FROM 'constant'
          OR current_rule.definition#>'{scopes,0,values,values}' IS DISTINCT FROM rule_values
          OR coalesce(current_rule.definition#>>'{scopes,0,whole_dimension}','false')<>'false'
          OR coalesce(current_rule.definition->'clearances','[]'::jsonb)<>'[]'::jsonb THEN
            RAISE EXCEPTION 'A managed sharing rule was changed; review its policy first' USING ERRCODE='23514';
        END IF;
        -- An item that stays open keeps its opened rule, and its audience keeps
        -- the key while the new decision is applied.
        IF current_rule.managed_for=lodge_private.sharing_open_managed_for(source.source_id)
          AND current_rule.definition=open_definition THEN
            CONTINUE;
        END IF;
        DELETE FROM public.access_principal_grants WHERE project_id=p_project AND source_id=current_rule.id;
        DELETE FROM public.access_rules WHERE project_id=p_project AND id=current_rule.id;
    END LOOP;
    UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
        finished_at=CASE WHEN status='queued' THEN now() ELSE NULL END
    WHERE project_id=p_project AND kind='sharing_apply' AND payload->>'sharing_source'=source.source_id::text
        AND status IN ('queued','running');
    FOR recipient IN SELECT value FROM jsonb_array_elements(p_recipients) LOOP
        selector:=CASE WHEN recipient->>'principal_kind' IN ('user','service_account','guest') THEN jsonb_build_object(
          'source','direct','principal_kind',recipient->>'principal_kind','principal_id',recipient->>'principal_id')
          ELSE jsonb_build_object('source',recipient->>'principal_kind','selector_id',recipient->>'principal_id') END;
        IF restricted THEN
            rule:=gen_random_uuid();
            INSERT INTO public.access_rules(id,tenant_id,project_id,kind,name,definition,managed_for,created_by,updated_by)
            VALUES(rule,tenant,p_project,'grant','Shared with '||lodge_private.sharing_principal_label(p_project,
                recipient->>'principal_kind',(recipient->>'principal_id')::uuid),
              jsonb_build_object('kind','grant','selector',selector,'scopes',jsonb_build_array(jsonb_build_object(
                'dimension_id',source.dimension_id,'values',jsonb_build_object('source','constant',
                'values',jsonb_build_array('admitted')))),'clearances','[]'::jsonb),
              'sharing:'||source.source_id::text||':'||(recipient->>'principal_kind')||':'||(recipient->>'principal_id'),actor,actor);
        END IF;
        IF edit_restricted AND recipient->>'role'='editor' THEN
            rule:=gen_random_uuid();
            INSERT INTO public.access_rules(id,tenant_id,project_id,kind,name,definition,managed_for,created_by,updated_by)
            VALUES(rule,tenant,p_project,'grant','Editing shared with '||lodge_private.sharing_principal_label(p_project,
                recipient->>'principal_kind',(recipient->>'principal_id')::uuid),
              jsonb_build_object('kind','grant','selector',selector,'scopes',jsonb_build_array(jsonb_build_object(
                'dimension_id',edit_dimension,'values',jsonb_build_object('source','constant',
                'values',jsonb_build_array('editor')))),'clearances','[]'::jsonb),
              'sharing:'||source.source_id::text||':'||(recipient->>'principal_kind')||':'||(recipient->>'principal_id')||':'||'edit',
              actor,actor);
        END IF;
    END LOOP;
    IF open_definition IS NOT NULL THEN
        PERFORM lodge_private.open_sharing_key(p_project,source.source_id,source.dimension_id,
            open_capability,actor);
    END IF;
    IF restricted THEN
        requirement:=public.lodge_intern_access_tuple(p_project,jsonb_build_array(jsonb_build_object(
            'dimension_id',source.dimension_id,'acceptable_keys',jsonb_build_array(source.key_id))),ARRAY[]::uuid[]);
    END IF;
    PERFORM public.lodge_set_access_contributions(p_project,'direct',source.source_id,jsonb_build_array(
        jsonb_build_object('target_kind',p_kind,'target_id',source.logical_id,'tuple_id',requirement)));
    DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=p_project
        AND target_kind=p_kind AND target_id=source.logical_id
        AND source_kind='direct' AND source_id=source.source_id;
    IF edit_restricted THEN
        edit_requirement:=public.lodge_intern_access_tuple(p_project,jsonb_build_array(jsonb_build_object(
            'dimension_id',edit_dimension,'acceptable_keys',jsonb_build_array(edit_key))),ARRAY[]::uuid[]);
        INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
            operation,property_name,source_kind,source_id,tuple_id)
        VALUES(p_project,p_kind,source.logical_id,'write','','direct',source.source_id,edit_requirement);
    END IF;
    -- Only rules not yet given out need a job: re-saving an unchanged open item queues nothing.
    IF EXISTS(SELECT 1 FROM lodge_private.sharing_rules(p_project,source.source_id) r
      WHERE r.applied_version<>r.version) THEN
        job:=gen_random_uuid();
        INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
        VALUES(job,tenant,p_project,'sharing_apply',jsonb_build_object('sharing_source',source.source_id,
            'asset_kind',p_kind,'asset_id',p_asset,
            'sharing_revision',lodge_private.sharing_revision(p_project,p_kind,p_asset)),actor);
    END IF;
    INSERT INTO lodge_private.access_sharing_decisions(project_id,source_id,target_kind,target_id,
        actor_id,previous_revision,decision)
    VALUES(p_project,source.source_id,p_kind,source.logical_id,actor,p_revision,
        lodge_private.sharing_state(p_project,p_kind,p_asset));
    RETURN lodge_private.sharing_state(p_project,p_kind,p_asset);
END
$fn$;

-- Moving an item into My files makes it private to the owner. An opened rule
-- left in place would keep the item open to the whole project.
CREATE OR REPLACE FUNCTION lodge_private.library_make_private(
    p_project uuid, p_kind text, p_asset uuid, p_owner uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    tenant uuid;
    rule uuid := gen_random_uuid();
    requirement uuid;
    previous text;
    opened uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT * INTO source FROM lodge_private.sharing_source(p_project, p_kind, p_asset);
    IF EXISTS (
        SELECT 1 FROM public.access_requirement_contributions c
        WHERE c.project_id = p_project AND c.target_kind = p_kind
          AND c.target_id = source.logical_id AND c.source_kind = 'direct'
          AND c.source_id = source.source_id
    ) THEN
        RETURN;
    END IF;
    -- Never leave an item open in the My files of someone who has left.
    IF NOT coalesce(lodge_private.sharing_principal_current(p_project, 'user', p_owner), false) THEN
        RAISE EXCEPTION 'The owner of this My files is no longer active' USING ERRCODE = '42501';
    END IF;
    previous := lodge_private.sharing_revision(p_project, p_kind, p_asset);
    SELECT tenant_id INTO tenant FROM public.projects WHERE id = p_project;
    SELECT r.id INTO opened FROM public.access_rules r
    WHERE r.project_id = p_project
      AND r.managed_for = lodge_private.sharing_open_managed_for(source.source_id);
    IF opened IS NOT NULL THEN
        PERFORM lodge_private.sharing_withdraw_rule(p_project, opened);
    END IF;
    IF source.dimension_id IS NULL THEN
        source.dimension_id := gen_random_uuid();
        source.key_id := gen_random_uuid();
        INSERT INTO public.access_dimensions(id, tenant_id, project_id, kind, key, name)
        VALUES (source.dimension_id, tenant, p_project, 'scope',
                'sharing_' || replace(source.source_id::text, '-', ''), 'Shared recipients');
        INSERT INTO public.access_keys(id, tenant_id, project_id, dimension_id, value, name)
        VALUES (source.key_id, tenant, p_project, source.dimension_id, 'admitted', 'Shared recipient');
    END IF;
    INSERT INTO public.access_rules(id, tenant_id, project_id, kind, name, definition, managed_for,
                                    applied_version, created_by, updated_by)
    VALUES (rule, tenant, p_project, 'grant',
            'Shared with ' || lodge_private.sharing_principal_label(p_project, 'user', p_owner),
            jsonb_build_object('kind', 'grant',
                'selector', jsonb_build_object('source', 'direct', 'principal_kind', 'user',
                                               'principal_id', p_owner::text),
                'scopes', jsonb_build_array(jsonb_build_object(
                    'dimension_id', source.dimension_id,
                    'values', jsonb_build_object('source', 'constant',
                                                 'values', jsonb_build_array('admitted')))),
                'clearances', '[]'::jsonb),
            'sharing:' || source.source_id::text || ':user:' || p_owner::text,
            1, p_owner, p_owner);
    INSERT INTO public.access_principal_grants
        (tenant_id, project_id, principal_kind, principal_id, key_id, source_kind, source_id)
    VALUES (tenant, p_project, 'user', p_owner::text, source.key_id, 'direct', rule);
    requirement := public.lodge_intern_access_tuple(p_project, jsonb_build_array(jsonb_build_object(
        'dimension_id', source.dimension_id, 'acceptable_keys', jsonb_build_array(source.key_id))),
        ARRAY[]::uuid[]);
    PERFORM public.lodge_set_access_contributions(p_project, 'direct', source.source_id,
        jsonb_build_array(jsonb_build_object(
            'target_kind', p_kind, 'target_id', source.logical_id, 'tuple_id', requirement)));
    INSERT INTO lodge_private.access_sharing_decisions
        (project_id, source_id, target_kind, target_id, actor_id, previous_revision, decision)
    VALUES (p_project, source.source_id, p_kind, source.logical_id, p_owner, previous,
            lodge_private.sharing_state(p_project, p_kind, p_asset));
END
$fn$;

-- An item leaving My files opens to its new folder's audience: its sharing
-- restriction and recipients are withdrawn, exactly as saving an unrestricted
-- share would. The placement or folder trigger that follows gives its viewing
-- key to that audience when the destination admits one. A move that asks to
-- keep the sharing list sets lodge.library_keep_sharing for its transaction.
CREATE OR REPLACE FUNCTION lodge_private.library_leave_personal(
    p_project uuid, p_kind text, p_asset uuid, p_owner uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    managed record;
    previous text;
    actor uuid := coalesce(lodge_private.library_actor(), p_owner);
BEGIN
    IF current_setting('lodge.library_keep_sharing', true) = 'on' THEN
        RETURN;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT * INTO source FROM lodge_private.sharing_source(p_project, p_kind, p_asset);
    IF NOT EXISTS (
        SELECT 1 FROM public.access_requirement_contributions c
        WHERE c.project_id = p_project AND c.target_kind = p_kind
          AND c.target_id = source.logical_id AND c.source_kind = 'direct'
          AND c.source_id = source.source_id
    ) THEN
        RETURN;
    END IF;
    previous := lodge_private.sharing_revision(p_project, p_kind, p_asset);
    FOR managed IN SELECT * FROM lodge_private.sharing_rules(p_project, source.source_id) LOOP
        DELETE FROM public.access_principal_grants
        WHERE project_id = p_project AND source_id = managed.id;
        DELETE FROM public.access_rules WHERE project_id = p_project AND id = managed.id;
    END LOOP;
    UPDATE public.access_work
    SET status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE 'cancelling' END,
        finished_at = CASE WHEN status = 'queued' THEN now() ELSE NULL END
    WHERE project_id = p_project AND kind = 'sharing_apply'
      AND payload->>'sharing_source' = source.source_id::text
      AND status IN ('queued', 'running');
    PERFORM public.lodge_set_access_contributions(p_project, 'direct', source.source_id,
        jsonb_build_array(jsonb_build_object(
            'target_kind', p_kind, 'target_id', source.logical_id, 'tuple_id', NULL)));
    INSERT INTO lodge_private.access_sharing_decisions
        (project_id, source_id, target_kind, target_id, actor_id, previous_revision, decision)
    VALUES (p_project, source.source_id, p_kind, source.logical_id, actor, previous,
            lodge_private.sharing_state(p_project, p_kind, p_asset));
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.sharing_open_managed_for(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_open_class(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_open_capability(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_open_definition(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_has_key(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.open_sharing_key(uuid, uuid, uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_withdraw_rule(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_reconcile_open(uuid, text, uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_apply_opened(uuid, uuid[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.placement_sharing_open() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.folder_sharing_open() FROM PUBLIC;
