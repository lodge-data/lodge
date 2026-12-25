-- One queued refresh per record held by a rule with no sheet recorded for it.
-- A record already queued keeps its one pending refresh.
INSERT INTO public.access_work(tenant_id,project_id,kind,asset_kind,target_id)
SELECT DISTINCT p.tenant_id,h.project_id,'record',h.target_kind,
    coalesce(nullif(h.instance_id,'00000000-0000-0000-0000-000000000000'::uuid),h.target_id)::text
FROM lodge_private.access_record_holds h
JOIN public.projects p ON p.id=h.project_id
WHERE h.source_kind='rule' AND NOT EXISTS(
    SELECT 1 FROM lodge_private.access_hold_sources s
    WHERE s.project_id=h.project_id AND s.rule_id=h.rule_id
      AND s.target_kind=h.target_kind AND s.instance_id=h.instance_id)
ON CONFLICT (project_id,asset_kind,target_id) WHERE kind='record' AND status='queued'
DO NOTHING;
