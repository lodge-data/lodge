CREATE TABLE lodge_private.auth_assertion_key (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    key bytea NOT NULL CHECK (octet_length(key) = 32),
    oidc_issuer text,
    saml_issuer text
);
CREATE TABLE lodge_private.auth_claim_receipts (
    nonce uuid PRIMARY KEY,
    expires_at timestamptz NOT NULL
);
CREATE INDEX auth_claim_receipts_expiry ON lodge_private.auth_claim_receipts(expires_at);
ALTER TABLE lodge_private.auth_assertion_key ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.auth_claim_receipts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.auth_assertion_key, lodge_private.auth_claim_receipts FROM PUBLIC;

-- Authentication holds the signing key. A runtime database credential does not.
-- The signature covers the exact UTF-8 bytes, including all claims and identity
-- fields. The short lifetime and consumed nonce prevent replay after revocation.
CREATE FUNCTION lodge_private.verify_auth_assertion(
    p_payload text, p_signature text, p_audience text
)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    receipt jsonb;
    secret bytea;
    expected bytea;
    nonce uuid;
    issued bigint;
    expires bigint;
    now_seconds bigint := floor(extract(epoch FROM clock_timestamp()));
BEGIN
    IF p_payload IS NULL OR octet_length(p_payload) > 65536
       OR p_signature IS NULL OR p_signature !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid verified authentication assertion' USING ERRCODE = '42501';
    END IF;
    SELECT key INTO secret FROM lodge_private.auth_assertion_key WHERE singleton;
    IF secret IS NULL THEN
        RAISE EXCEPTION 'Authentication assertion verifier is not provisioned'
            USING ERRCODE = '55000';
    END IF;
    expected := public.hmac(convert_to(p_payload, 'UTF8'), secret, 'sha256');
    IF public.digest(expected, 'sha256') IS DISTINCT FROM
       public.digest(decode(p_signature, 'hex'), 'sha256') THEN
        RAISE EXCEPTION 'Invalid verified authentication assertion' USING ERRCODE = '42501';
    END IF;
    BEGIN
        receipt := p_payload::jsonb;
        nonce := (receipt->>'nonce')::uuid;
        issued := (receipt->>'iat')::bigint;
        expires := (receipt->>'exp')::bigint;
    EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION 'Invalid verified authentication assertion' USING ERRCODE = '42501';
    END;
    IF receipt->>'v' IS DISTINCT FROM '1'
       OR nullif(p_audience, '') IS NULL OR receipt->>'aud' IS DISTINCT FROM p_audience
       OR nonce IS NULL OR issued IS NULL OR expires IS NULL
       OR expires <= now_seconds OR issued > now_seconds + 2
       OR expires - issued NOT BETWEEN 1 AND 20 THEN
        RAISE EXCEPTION 'Invalid verified authentication assertion' USING ERRCODE = '42501';
    END IF;
    DELETE FROM lodge_private.auth_claim_receipts WHERE auth_claim_receipts.nonce IN (
        SELECT old.nonce FROM lodge_private.auth_claim_receipts old
        WHERE old.expires_at < clock_timestamp() LIMIT 100 FOR UPDATE SKIP LOCKED
    );
    INSERT INTO lodge_private.auth_claim_receipts(nonce, expires_at)
    VALUES (nonce, to_timestamp(expires)) ON CONFLICT DO NOTHING;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Invalid verified authentication assertion' USING ERRCODE = '42501';
    END IF;
    RETURN receipt;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.verify_auth_assertion(text, text, text) FROM PUBLIC;

CREATE FUNCTION lodge_record_verified_auth_claims(p_payload text, p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    receipt jsonb;
    tenant uuid;
    kind text;
    principal text;
    v_issuer text;
    v_subject text;
    valid_identity boolean;
BEGIN
    receipt := lodge_private.verify_auth_assertion(
        p_payload, p_signature, 'lodge-db:issuer-verified-claims'
    );
    BEGIN
        tenant := (receipt->>'tenant')::uuid;
        kind := receipt->>'kind';
        principal := receipt->>'principal';
        v_issuer := receipt->>'issuer';
        v_subject := receipt->>'subject';
    EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION 'Invalid verified authentication assertion' USING ERRCODE = '42501';
    END;
    IF kind IS NULL OR kind NOT IN ('user', 'guest')
       OR nullif(btrim(principal), '') IS NULL
       OR nullif(btrim(v_issuer), '') IS NULL OR length(v_issuer) > 2048
       OR nullif(btrim(v_subject), '') IS NULL OR length(v_subject) > 2048
       OR jsonb_typeof(receipt->'claims') IS DISTINCT FROM 'object'
       OR tenant IS DISTINCT FROM nullif(current_setting('lodge.tenant_id', true), '')::uuid
       OR kind IS DISTINCT FROM nullif(current_setting('lodge.principal_kind', true), '')
       OR principal IS DISTINCT FROM nullif(current_setting('lodge.principal_id', true), '') THEN
        RAISE EXCEPTION 'Invalid verified authentication assertion' USING ERRCODE = '42501';
    END IF;
    IF kind = 'user' THEN
        SELECT EXISTS (
            SELECT 1 FROM public.users u
            LEFT JOIN public.tenant_oidc_configs tc ON tc.tenant_id = u.tenant_id
            WHERE u.id::text = principal
              AND u.tenant_id IS NOT DISTINCT FROM tenant AND u.is_active
              AND u.external_id = v_subject AND (
                (u.auth_provider = 'oidc' AND rtrim(v_issuer, '/') = rtrim(
                    CASE WHEN tc.id IS NOT NULL THEN
                        CASE WHEN tc.enabled THEN tc.provider_url END
                    ELSE (SELECT k.oidc_issuer FROM lodge_private.auth_assertion_key k)
                    END, '/'))
                OR (u.auth_provider = 'saml' AND v_issuer = (
                    SELECT k.saml_issuer FROM lodge_private.auth_assertion_key k
                ))
              )
        ) INTO valid_identity;
    ELSE
        SELECT EXISTS (
            SELECT 1 FROM public.guests g
            JOIN public.guest_identities i ON i.guest_id = g.id
            WHERE g.id::text = principal AND g.tenant_id IS NOT DISTINCT FROM tenant
              AND i.tenant_id IS NOT DISTINCT FROM tenant
              AND i.issuer = v_issuer AND i.subject = v_subject AND g.status <> 'suspended'
        ) INTO valid_identity;
    END IF;
    IF NOT valid_identity THEN
        RAISE EXCEPTION 'Invalid verified authentication assertion' USING ERRCODE = '42501';
    END IF;
    DELETE FROM public.principal_verified_claims c
    WHERE c.principal_kind = kind AND c.principal_id = principal AND c.issuer <> v_issuer;
    INSERT INTO public.principal_verified_claims(
        tenant_id, principal_kind, principal_id, issuer, claims
    ) VALUES (tenant, kind, principal, v_issuer, receipt->'claims')
    ON CONFLICT (principal_kind, principal_id, issuer) DO UPDATE
    SET claims = EXCLUDED.claims, verified_at = clock_timestamp()
    WHERE principal_verified_claims.claims IS DISTINCT FROM EXCLUDED.claims;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_record_verified_auth_claims(text, text) FROM PUBLIC;
