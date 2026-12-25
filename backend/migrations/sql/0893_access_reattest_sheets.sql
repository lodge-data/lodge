-- One re-check per confirmed sheet approval of an enabled rule's current
-- version, run as the person who confirmed it. An approval with a re-check
-- already queued or running gets no second one.
INSERT INTO public.access_work(tenant_id,project_id,kind,payload,requested_by)
SELECT r.tenant_id,a.project_id,'input_approve',
    jsonb_build_object('approval_id',a.id,'reattest',true),a.actor_id
FROM public.access_input_approvals a
JOIN public.access_rules r ON r.id=a.rule_id AND r.project_id=a.project_id
WHERE a.source_kind='mapping' AND a.completed_at IS NOT NULL AND a.revoked_at IS NULL
  AND r.enabled AND r.version=a.rule_version
  AND NOT EXISTS(SELECT 1 FROM public.access_work w
      WHERE w.project_id=a.project_id AND w.kind='input_approve'
        AND w.payload->>'approval_id'=a.id::text
        AND w.payload ? 'reattest' AND w.status IN ('queued','running','cancelling'));
