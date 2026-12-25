CREATE OR REPLACE FUNCTION public.lodge_hidden_properties(p_kind text,p_ids uuid[])
RETURNS TABLE(target_id uuid,property_name text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT DISTINCT requested.id,r.property_name FROM unnest(p_ids) requested(id)
    LEFT JOIN lodge_private.asset_access_instances i ON i.asset_kind=p_kind AND i.asset_id=requested.id
    JOIN lodge_private.access_field_sources r ON (i.project_id IS NULL OR r.project_id=i.project_id)
        AND r.target_kind=p_kind AND r.target_id=coalesce(i.logical_asset_id,requested.id)
    JOIN public.projects p ON p.id=r.project_id
    WHERE public.lodge_has_access_principal()
      AND (nullif(current_setting('lodge.tenant_id',true),'') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id=nullif(current_setting('lodge.tenant_id',true),'')::uuid)
      AND NOT EXISTS(SELECT 1 FROM public.principal_visible_tuples v
        WHERE v.project_id=r.project_id AND v.tuple_id=r.tuple_id
          AND v.principal_kind=current_setting('lodge.principal_kind',true)
          AND v.principal_id=current_setting('lodge.principal_id',true))
$fn$;
