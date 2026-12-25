CREATE TABLE lodge_private.guest_state_receipts (
    backend integer NOT NULL,
    transaction_id bigint NOT NULL,
    actor_kind text,
    actor_id text,
    tenant_id uuid,
    relation_name text NOT NULL,
    mutation text NOT NULL,
    row_id uuid NOT NULL,
    row_hash text NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (backend, transaction_id, relation_name, mutation, row_id, row_hash)
);
CREATE INDEX guest_state_receipts_expiry ON lodge_private.guest_state_receipts(expires_at);
ALTER TABLE lodge_private.guest_state_receipts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.guest_state_receipts FROM PUBLIC;

CREATE FUNCTION lodge_authorize_guest_state(p_payload text, p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    receipt jsonb := lodge_private.verify_auth_assertion(
        p_payload, p_signature, 'lodge-db:guest-state'
    );
    relation_name text := receipt->>'table';
    purpose text := receipt->>'purpose';
    allowed text[];
    canonical jsonb;
BEGIN
    allowed := CASE purpose
        WHEN 'identity.sign_in' THEN ARRAY['guests','guest_identities','principal_record_links']
        WHEN 'link.issue' THEN ARRAY['guest_sign_in_links']
        WHEN 'link.redeem' THEN ARRAY['guests','guest_sign_in_links','guest_sessions','principal_record_links']
        WHEN 'session.revoke' THEN ARRAY['guest_sessions']
        WHEN 'admin.guest' THEN ARRAY['guests','guest_guardianships']
        WHEN 'admin.link' THEN ARRAY['guests','principal_record_links']
        WHEN 'consent' THEN ARRAY['guest_consents']
    END;
    IF allowed IS NULL OR NOT relation_name = ANY(allowed)
       OR receipt->>'mutation' NOT IN ('insert','update','delete')
       OR jsonb_typeof(receipt->'row') IS DISTINCT FROM 'object'
       OR (receipt->>'tenant')::uuid IS DISTINCT FROM
           nullif(current_setting('lodge.tenant_id', true), '')::uuid
       OR receipt->>'actor_kind' IS DISTINCT FROM
           nullif(current_setting('lodge.principal_kind', true), '')
       OR receipt->>'actor' IS DISTINCT FROM
           nullif(current_setting('lodge.principal_id', true), '') THEN
        RAISE EXCEPTION 'Guest state mutation is not authorized' USING ERRCODE = '42501';
    END IF;
    EXECUTE format('SELECT to_jsonb(jsonb_populate_record(NULL::public.%I, $1))', relation_name)
        INTO canonical USING receipt->'row';
    IF canonical->>'id' IS DISTINCT FROM receipt->>'id'
       OR (canonical->>'tenant_id')::uuid IS DISTINCT FROM (receipt->>'tenant')::uuid THEN
        RAISE EXCEPTION 'Guest state mutation is not authorized' USING ERRCODE = '42501';
    END IF;
    DELETE FROM lodge_private.guest_state_receipts WHERE ctid IN (
        SELECT old.ctid FROM lodge_private.guest_state_receipts old
        WHERE old.expires_at < clock_timestamp() LIMIT 100
    );
    INSERT INTO lodge_private.guest_state_receipts(
        backend, transaction_id, actor_kind, actor_id, tenant_id,
        relation_name, mutation, row_id, row_hash, expires_at
    ) VALUES (
        pg_backend_pid(), txid_current(), receipt->>'actor_kind', receipt->>'actor',
        (receipt->>'tenant')::uuid, relation_name, receipt->>'mutation',
        (receipt->>'id')::uuid,
        encode(public.digest(convert_to(canonical::text, 'UTF8'), 'sha256'), 'hex'),
        to_timestamp((receipt->>'exp')::bigint)
    ) ON CONFLICT DO NOTHING;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_authorize_guest_state(text, text) FROM PUBLIC;

CREATE FUNCTION lodge_private.guard_guest_state() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    role_name text := CASE WHEN current_setting('role', true) IN ('', 'none')
        THEN session_user ELSE current_setting('role', true) END;
    row_data jsonb := CASE WHEN TG_OP = 'DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
    privileged boolean;
    guest_ids uuid[];
BEGIN
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE')
    INTO privileged FROM pg_roles r JOIN pg_class c ON c.oid = TG_RELID
    WHERE r.rolname = role_name;
    IF coalesce(privileged, false) THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF EXISTS (
        SELECT 1 FROM lodge_private.guest_state_receipts a
        WHERE a.backend = pg_backend_pid() AND a.transaction_id = txid_current()
          AND a.actor_kind IS NOT DISTINCT FROM nullif(current_setting('lodge.principal_kind', true), '')
          AND a.actor_id IS NOT DISTINCT FROM nullif(current_setting('lodge.principal_id', true), '')
          AND a.tenant_id IS NOT DISTINCT FROM nullif(current_setting('lodge.tenant_id', true), '')::uuid
          AND a.relation_name = TG_TABLE_NAME AND a.mutation = lower(TG_OP)
          AND a.expires_at > clock_timestamp()
          AND a.row_id = (row_data->>'id')::uuid
          AND a.row_hash = encode(public.digest(convert_to(row_data::text, 'UTF8'), 'sha256'), 'hex')
    ) THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    -- Foreign-key metadata cleanup may only null reference fields. It cannot
    -- change identity, credentials, status, consent evidence or consent state.
    IF TG_OP = 'UPDATE' AND pg_trigger_depth() > 1 AND
       (to_jsonb(NEW) - ARRAY['created_by','suspended_by','linked_by','guardian_guest_id',
            'granted_by_user_id','granted_by_guest_id','revoked_by_user_id','revoked_by_guest_id']) =
       (to_jsonb(OLD) - ARRAY['created_by','suspended_by','linked_by','guardian_guest_id',
            'granted_by_user_id','granted_by_guest_id','revoked_by_user_id','revoked_by_guest_id']) AND
       NOT EXISTS (
           SELECT 1 FROM jsonb_each(to_jsonb(NEW)) n JOIN jsonb_each(to_jsonb(OLD)) o USING(key)
           WHERE n.value IS DISTINCT FROM o.value AND n.value <> 'null'::jsonb
       ) THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
        IF TG_TABLE_NAME IN ('guest_sign_in_links', 'guest_sessions') AND NOT EXISTS (
            SELECT 1 FROM public.app_workspaces a WHERE a.id = (row_data->>'app_workspace_id')::uuid
        ) THEN
            RETURN OLD;
        END IF;
        IF TG_TABLE_NAME = 'principal_record_links' AND (
            NOT EXISTS (SELECT 1 FROM public.entities e WHERE e.id = (row_data->>'entity_id')::uuid)
            OR NOT EXISTS (SELECT 1 FROM public.projects p WHERE p.id = (row_data->>'project_id')::uuid)
        ) THEN
            RETURN OLD;
        END IF;
        guest_ids := ARRAY[(row_data->>'guest_id')::uuid,
            (row_data->>'minor_guest_id')::uuid, (row_data->>'guardian_guest_id')::uuid];
        IF TG_TABLE_NAME = 'principal_record_links' AND row_data->>'principal_kind' = 'guest' THEN
            guest_ids := guest_ids || (row_data->>'principal_id')::uuid;
        END IF;
        IF EXISTS (
            SELECT 1 FROM lodge_private.guest_state_receipts a
            WHERE a.backend = pg_backend_pid() AND a.transaction_id = txid_current()
              AND a.relation_name = 'guests' AND a.mutation = 'delete'
              AND a.row_id = ANY(guest_ids)
              AND a.expires_at > clock_timestamp()
              AND a.actor_kind IS NOT DISTINCT FROM nullif(current_setting('lodge.principal_kind', true), '')
              AND a.actor_id IS NOT DISTINCT FROM nullif(current_setting('lodge.principal_id', true), '')
              AND a.tenant_id IS NOT DISTINCT FROM nullif(current_setting('lodge.tenant_id', true), '')::uuid
        ) THEN
            RETURN OLD;
        END IF;
    END IF;
    RAISE EXCEPTION 'Guest state mutation is not authorized' USING ERRCODE = '42501';
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.guard_guest_state() FROM PUBLIC;

DO $install$
DECLARE relation_name text;
BEGIN
    FOREACH relation_name IN ARRAY ARRAY['guests','guest_identities','guest_sessions',
        'guest_sign_in_links','guest_consents','guest_guardianships','principal_record_links'] LOOP
        EXECUTE format('CREATE TRIGGER lodge_guest_state_write_guard '
            'BEFORE INSERT OR UPDATE OR DELETE ON public.%I '
            'FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_guest_state()', relation_name);
    END LOOP;
END
$install$;
