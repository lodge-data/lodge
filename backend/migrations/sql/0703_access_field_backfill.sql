INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,
    property_name,source_kind,source_id,tuple_id)
SELECT p.tenant_id,r.project_id,r.target_kind,r.target_id,r.property_name,'direct',r.rule_id,r.tuple_id
FROM lodge_private.property_rule_contributions r JOIN public.projects p ON p.id=r.project_id
JOIN lodge_private.sealed_requirements s ON s.id=r.rule_id AND s.project_id=r.project_id
    AND s.target_kind=r.target_kind AND s.target_id=r.target_id AND s.property_name=r.property_name
    AND s.operation='read' AND s.removed_at IS NULL
ON CONFLICT(project_id,target_kind,target_id,property_name,source_kind,source_id) DO NOTHING;
DELETE FROM lodge_private.property_rule_contributions r USING lodge_private.sealed_requirements s
WHERE s.id=r.rule_id AND s.project_id=r.project_id AND s.target_kind=r.target_kind AND s.target_id=r.target_id
    AND s.property_name=r.property_name AND s.operation='read' AND s.removed_at IS NULL;
