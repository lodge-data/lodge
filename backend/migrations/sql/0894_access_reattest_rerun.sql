-- One re-check per confirmed sheet approval of an enabled rule's current
-- version whose sheet is unchanged, unless the current worker already
-- re-checked it or a re-check of it is pending.
INSERT INTO public.access_work(tenant_id,project_id,kind,payload,requested_by)
SELECT r.tenant_id,a.project_id,'input_approve',
    jsonb_build_object('approval_id',a.id,'reattest',true),a.actor_id
FROM public.access_input_approvals a
JOIN public.access_rules r ON r.id=a.rule_id AND r.project_id=a.project_id
JOIN public.tabular_ontology_mappings m ON m.id=a.mapping_id AND m.project_id=a.project_id
WHERE a.source_kind='mapping' AND a.completed_at IS NOT NULL AND a.revoked_at IS NULL
  AND r.enabled AND r.version=a.rule_version
  AND m.status='active' AND a.source_snapshot->'mapping'=to_jsonb(m)
  AND NOT EXISTS(SELECT 1 FROM public.access_work w
      WHERE w.project_id=a.project_id AND w.kind='input_approve'
        AND w.payload->>'approval_id'=a.id::text AND w.payload ? 'reattest'
        AND (w.status IN ('queued','running','cancelling')
             OR (w.status='succeeded' AND w.result ? 'reattested')));
