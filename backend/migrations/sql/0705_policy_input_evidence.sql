-- Preserve verified historical decisions without fabricating a human approver.
-- Only the actual conversion transaction can create or extend this evidence.
ALTER TABLE public.access_input_approvals ALTER COLUMN actor_id DROP NOT NULL;
ALTER TABLE public.access_input_approvals ADD CONSTRAINT access_input_approval_actor
    CHECK ((source_kind='migration')=(actor_id IS NULL));

CREATE TABLE lodge_private.policy_conversion_inputs (
    approval_id uuid PRIMARY KEY,
    tenant_id uuid,
    project_id uuid NOT NULL,
    rule_id uuid NOT NULL,
    rule_version integer NOT NULL,
    rule_definition jsonb NOT NULL,
    conversion_context jsonb NOT NULL,
    source_snapshot jsonb NOT NULL,
    source_digest text NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE lodge_private.policy_conversion_inputs ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.policy_conversion_inputs FROM PUBLIC;

CREATE FUNCTION lodge_private.guard_policy_conversion_inputs() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    RAISE EXCEPTION 'Original policy conversion evidence is immutable' USING ERRCODE='23514';
END
$fn$;
CREATE TRIGGER lodge_policy_conversion_inputs_immutable
BEFORE UPDATE OR DELETE ON lodge_private.policy_conversion_inputs
FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_policy_conversion_inputs();
REVOKE ALL ON FUNCTION lodge_private.guard_policy_conversion_inputs() FROM PUBLIC;

CREATE FUNCTION lodge_private.require_policy_conversion() RETURNS jsonb
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE context jsonb;
BEGIN
    IF to_regprocedure('lodge_private.policy_conversion_context()') IS NOT NULL THEN
        EXECUTE 'SELECT lodge_private.policy_conversion_context()' INTO context;
    END IF;
    IF context->>'revision' IS NULL OR context->>'revision' NOT IN ('0705','0706')
       OR context->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text THEN
        RAISE EXCEPTION 'An active policy conversion transaction is required' USING ERRCODE='42501';
    END IF;
    RETURN context;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.guard_input_approval_identity() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule public.access_rules%ROWTYPE; context jsonb; original_snapshot jsonb; evidence_digest text;
BEGIN
    IF TG_OP='INSERT' THEN
        SELECT * INTO rule FROM public.access_rules WHERE id=NEW.rule_id AND enabled AND version=NEW.rule_version;
        IF rule.id IS NULL OR rule.project_id IS DISTINCT FROM NEW.project_id OR rule.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
            RAISE EXCEPTION 'Input approval must match the exact current rule' USING ERRCODE='23514';
        END IF;
        NEW.rule_definition:=rule.definition;
        IF NEW.source_kind='migration' THEN
            context:=lodge_private.require_policy_conversion();
            IF jsonb_typeof(NEW.source_snapshot->'sources') IS DISTINCT FROM 'array'
               OR jsonb_array_length(NEW.source_snapshot->'sources')=0
               OR EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.source_snapshot->'sources') s
                    WHERE jsonb_typeof(s) IS DISTINCT FROM 'object') THEN
                RAISE EXCEPTION 'Complete original policy sources are required' USING ERRCODE='23514';
            END IF;
            original_snapshot:=NEW.source_snapshot || jsonb_build_object('conversion',context);
            evidence_digest:=encode(public.digest(convert_to(original_snapshot::text,'UTF8'),'sha256'),'hex');
            INSERT INTO lodge_private.policy_conversion_inputs(approval_id,tenant_id,project_id,
                rule_id,rule_version,rule_definition,conversion_context,source_snapshot,source_digest)
            VALUES(NEW.id,NEW.tenant_id,NEW.project_id,NEW.rule_id,NEW.rule_version,
                NEW.rule_definition,context,original_snapshot,evidence_digest);
            -- Rule administrators receive only an opaque audit reference. Full
            -- historical identity values and source metadata remain private.
            NEW.source_snapshot:=jsonb_build_object('conversion',context,
                'evidence_id',NEW.id,
                'source_count',jsonb_array_length(original_snapshot->'sources'));
        END IF;
    ELSIF (to_jsonb(NEW)-ARRAY['completed_at','revoked_at']) IS DISTINCT FROM
          (to_jsonb(OLD)-ARRAY['completed_at','revoked_at'])
       OR (OLD.completed_at IS NOT NULL AND NEW.completed_at IS DISTINCT FROM OLD.completed_at)
       OR (OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at) THEN
        RAISE EXCEPTION 'Input approval evidence is immutable' USING ERRCODE='23514';
    ELSIF NEW.source_kind='migration' AND OLD.completed_at IS NULL AND NEW.completed_at IS NOT NULL THEN
        context:=lodge_private.require_policy_conversion();
        IF NEW.source_snapshot->'conversion' IS DISTINCT FROM context THEN
            RAISE EXCEPTION 'Policy conversion evidence belongs to another transaction' USING ERRCODE='42501';
        END IF;
    END IF;
    RETURN NEW;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.attest_access_inputs(p_approval uuid,p_kind text,p_rows jsonb)
RETURNS integer LANGUAGE plpgsql SECURITY INVOKER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE approval public.access_input_approvals%ROWTYPE; rule public.access_rules%ROWTYPE;
    written integer; context jsonb;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM pg_roles r JOIN pg_class c ON c.oid='access_rules'::regclass
        WHERE r.rolname=current_user AND (r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid,c.relowner,'USAGE'))) THEN
        RAISE EXCEPTION 'Trusted input approval worker required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO approval FROM public.access_input_approvals WHERE id=p_approval AND revoked_at IS NULL;
    SELECT * INTO rule FROM public.access_rules WHERE id=approval.rule_id AND project_id=approval.project_id
        AND enabled AND version=approval.rule_version AND definition=approval.rule_definition;
    IF rule.id IS NULL THEN RAISE EXCEPTION 'Input approval is stale' USING ERRCODE='23514'; END IF;
    IF approval.source_kind='migration' THEN
        context:=lodge_private.require_policy_conversion();
        IF approval.source_snapshot->'conversion' IS DISTINCT FROM context THEN
            RAISE EXCEPTION 'Policy conversion evidence belongs to another transaction' USING ERRCODE='42501';
        END IF;
        IF NOT EXISTS(SELECT 1 FROM lodge_private.policy_conversion_inputs original
            WHERE original.approval_id=approval.id AND original.rule_id=rule.id
              AND original.rule_version=rule.version AND original.project_id=rule.project_id
              AND original.tenant_id IS NOT DISTINCT FROM rule.tenant_id
              AND original.rule_definition=rule.definition AND original.conversion_context=context
              AND original.approval_id::text=approval.source_snapshot->>'evidence_id') THEN
            RAISE EXCEPTION 'Original policy conversion evidence is unavailable' USING ERRCODE='42501';
        END IF;
    END IF;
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

-- Reusing a deleted primary key cannot reuse an earlier record's input review.
-- The immutable approval and original policy snapshots remain audit evidence.
CREATE INDEX ix_access_input_evidence_identity
    ON lodge_private.access_input_evidence(target_kind,target_id);
CREATE FUNCTION lodge_private.forget_access_input_identity() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF TG_OP='DELETE' OR NEW.id IS DISTINCT FROM OLD.id
       OR to_jsonb(NEW)->'project_id' IS DISTINCT FROM to_jsonb(OLD)->'project_id' THEN
        DELETE FROM lodge_private.access_input_evidence
        WHERE target_kind=TG_ARGV[0] AND target_id=OLD.id;
    END IF;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.require_policy_conversion() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.forget_access_input_identity() FROM PUBLIC;
