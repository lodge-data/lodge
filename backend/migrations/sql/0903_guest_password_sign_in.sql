CREATE OR REPLACE FUNCTION lodge_authorize_guest_state(p_payload text, p_signature text)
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
        WHEN 'session.extend' THEN ARRAY['guest_sessions']
        WHEN 'admin.guest' THEN ARRAY['guests','guest_guardianships']
        WHEN 'admin.link' THEN ARRAY['guests','principal_record_links']
        WHEN 'consent' THEN ARRAY['guest_consents']
        WHEN 'credential.enroll' THEN ARRAY['guest_credentials']
        WHEN 'credential.sign_in' THEN ARRAY['guests','guest_credentials','guest_sessions']
        WHEN 'admin.credential' THEN ARRAY['guest_credentials']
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
