CREATE TABLE guests (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    email text,
    display_name text NOT NULL DEFAULT '',
    status text NOT NULL,
    created_via text NOT NULL,
    is_minor boolean NOT NULL DEFAULT false,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    last_sign_in_at timestamptz,
    suspended_at timestamptz,
    suspended_by uuid REFERENCES users(id) ON DELETE SET NULL,
    suspended_reason text,
    facts_version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT ck_guests_status CHECK (status IN ('invited', 'active', 'suspended')),
    CONSTRAINT ck_guests_created_via CHECK (
        created_via IN ('invite', 'identity_provider', 'sign_in_link')
    ),
    CONSTRAINT ck_guests_email CHECK (email IS NULL OR email = lower(btrim(email)))
);
CREATE INDEX ix_guests_tenant_id ON guests(tenant_id);
CREATE UNIQUE INDEX ix_guests_tenant_email_unique ON guests(tenant_id, email)
    WHERE tenant_id IS NOT NULL AND email IS NOT NULL;
CREATE UNIQUE INDEX ix_guests_email_unique_no_tenant ON guests(email)
    WHERE tenant_id IS NULL AND email IS NOT NULL;

CREATE TABLE guest_identities (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    guest_id uuid NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
    issuer text NOT NULL,
    subject text NOT NULL,
    claims jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_sign_in_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT uq_guest_identities_subject UNIQUE NULLS NOT DISTINCT (tenant_id, issuer, subject)
);
CREATE INDEX ix_guest_identities_tenant_id ON guest_identities(tenant_id);
CREATE INDEX ix_guest_identities_guest_id ON guest_identities(guest_id);

CREATE TABLE guest_sign_in_links (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    app_workspace_id uuid NOT NULL REFERENCES app_workspaces(id) ON DELETE CASCADE,
    guest_id uuid NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
    token_hash text NOT NULL,
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT uq_guest_sign_in_links_token_hash UNIQUE (token_hash)
);
CREATE INDEX ix_guest_sign_in_links_tenant_id ON guest_sign_in_links(tenant_id);
CREATE INDEX ix_guest_sign_in_links_guest_id ON guest_sign_in_links(guest_id);
CREATE INDEX ix_guest_sign_in_links_app_workspace_id ON guest_sign_in_links(app_workspace_id);

CREATE TABLE guest_sessions (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    app_workspace_id uuid NOT NULL REFERENCES app_workspaces(id) ON DELETE CASCADE,
    guest_id uuid NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
    token_hash text NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT uq_guest_sessions_token_hash UNIQUE (token_hash)
);
CREATE INDEX ix_guest_sessions_tenant_id ON guest_sessions(tenant_id);
CREATE INDEX ix_guest_sessions_guest_id ON guest_sessions(guest_id);
CREATE INDEX ix_guest_sessions_app_workspace_id ON guest_sessions(app_workspace_id);

CREATE TABLE guest_guardianships (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    minor_guest_id uuid NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
    guardian_guest_id uuid NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
    relationship text NOT NULL,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT uq_guest_guardianships_pair UNIQUE (minor_guest_id, guardian_guest_id),
    CONSTRAINT ck_guest_guardianships_self CHECK (minor_guest_id <> guardian_guest_id),
    CONSTRAINT ck_guest_guardianships_relationship CHECK (
        relationship IN ('parent', 'guardian', 'other')
    )
);
CREATE INDEX ix_guest_guardianships_tenant_id ON guest_guardianships(tenant_id);
CREATE INDEX ix_guest_guardianships_minor_guest_id ON guest_guardianships(minor_guest_id);
CREATE INDEX ix_guest_guardianships_guardian_guest_id ON guest_guardianships(guardian_guest_id);

CREATE TABLE guest_consents (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    guest_id uuid NOT NULL REFERENCES guests(id) ON DELETE CASCADE,
    granted_by_guest_id uuid REFERENCES guests(id) ON DELETE SET NULL,
    granted_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
    granted_by_identity text NOT NULL,
    revoked_by_identity text,
    statement text NOT NULL,
    evidence text,
    granted_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoked_by_guest_id uuid REFERENCES guests(id) ON DELETE SET NULL,
    revoked_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT ck_guest_consents_grantor CHECK (
        (granted_by_guest_id IS NULL OR granted_by_user_id IS NULL) AND
        granted_by_identity ~ '^(user|guest):[0-9a-f-]{36}$'
    ),
    CONSTRAINT ck_guest_consents_revoker CHECK (
        revoked_at IS NULL OR ((revoked_by_guest_id IS NULL OR revoked_by_user_id IS NULL) AND
        revoked_by_identity ~ '^(user|guest):[0-9a-f-]{36}$')
    )
);
CREATE INDEX ix_guest_consents_tenant_id ON guest_consents(tenant_id);
CREATE INDEX ix_guest_consents_guest_id ON guest_consents(guest_id);
CREATE INDEX ix_guest_consents_active ON guest_consents(guest_id) WHERE revoked_at IS NULL;

CREATE TABLE principal_record_links (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    principal_kind text NOT NULL,
    principal_id text NOT NULL,
    entity_id uuid NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    identifier_kind text NOT NULL,
    identifier_value text NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    verified_at timestamptz,
    verified_by text,
    linked_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    CONSTRAINT uq_principal_record_links_pair UNIQUE (
        project_id, principal_kind, principal_id, entity_id
    ),
    CONSTRAINT ck_principal_record_links_kind CHECK (principal_kind = 'guest'),
    CONSTRAINT ck_principal_record_links_status CHECK (status IN ('pending', 'verified')),
    CONSTRAINT ck_principal_record_links_verified CHECK (
        (status = 'verified') = (verified_at IS NOT NULL AND verified_by IS NOT NULL)
    ),
    CONSTRAINT ck_principal_record_links_verified_by CHECK (
        verified_by IS NULL OR verified_by IN ('mailbox', 'identity_provider', 'staff')
    )
);
CREATE INDEX ix_principal_record_links_tenant_id ON principal_record_links(tenant_id);
CREATE INDEX ix_principal_record_links_project_id ON principal_record_links(project_id);
CREATE INDEX ix_principal_record_links_principal_id ON principal_record_links(principal_id);
CREATE INDEX ix_principal_record_links_entity_id ON principal_record_links(entity_id);

-- Only verified identity links feed relationship-based grants. Mirroring in
-- the same transaction lets the canonical invalidation trigger revoke stale
-- grants before an unlinked person can make another read.
CREATE FUNCTION lodge_private.sync_guest_record_link() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        DELETE FROM public.access_principal_links
        WHERE project_id = OLD.project_id AND principal_kind = OLD.principal_kind
          AND principal_id = OLD.principal_id AND entity_id = OLD.entity_id;
    END IF;
    IF TG_OP <> 'DELETE' AND NEW.status = 'verified' THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.guests g
            JOIN public.entities e ON e.id = NEW.entity_id
            JOIN public.projects p ON p.id = NEW.project_id
            WHERE NEW.principal_kind = 'guest' AND g.id::text = NEW.principal_id
              AND e.project_id = p.id AND e.tenant_id IS NOT DISTINCT FROM p.tenant_id
              AND g.tenant_id IS NOT DISTINCT FROM p.tenant_id
              AND NEW.tenant_id IS NOT DISTINCT FROM p.tenant_id
        ) THEN
            RAISE EXCEPTION 'The guest and linked record must belong to the same project tenant'
                USING ERRCODE = '23514';
        END IF;
        INSERT INTO public.access_principal_links(
            tenant_id, project_id, principal_kind, principal_id, entity_id, linked_by
        ) VALUES (
            NEW.tenant_id, NEW.project_id, NEW.principal_kind,
            NEW.principal_id, NEW.entity_id, NEW.linked_by
        ) ON CONFLICT (project_id, principal_kind, principal_id, entity_id) DO NOTHING;
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.sync_guest_record_link() FROM PUBLIC;
CREATE TRIGGER lodge_guest_record_link_changed
AFTER INSERT OR UPDATE OR DELETE ON principal_record_links
FOR EACH ROW EXECUTE FUNCTION lodge_private.sync_guest_record_link();

CREATE FUNCTION lodge_private.remove_guest_access_facts() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    DELETE FROM public.principal_record_links
        WHERE principal_kind = 'guest' AND principal_id = OLD.id::text;
    DELETE FROM public.access_principal_links
        WHERE principal_kind = 'guest' AND principal_id = OLD.id::text;
    DELETE FROM public.principal_verified_claims
        WHERE principal_kind = 'guest' AND principal_id = OLD.id::text;
    DELETE FROM public.access_principal_grants
        WHERE principal_kind = 'guest' AND principal_id = OLD.id::text;
    RETURN OLD;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.remove_guest_access_facts() FROM PUBLIC;
CREATE TRIGGER lodge_guest_removed AFTER DELETE ON guests
FOR EACH ROW EXECUTE FUNCTION lodge_private.remove_guest_access_facts();

-- A published app now has a third audience: guests an administrator invited, signed
-- in by a Lodge-issued link, with no identity provider of the owner's to verify.
ALTER TABLE public_app_access_policies DROP CONSTRAINT ck_public_app_access_policies_mode;
ALTER TABLE public_app_access_policies ADD CONSTRAINT ck_public_app_access_policies_mode
    CHECK (mode IN ('link', 'signed_in', 'guest_link'));
ALTER TABLE public_app_access_policies DROP CONSTRAINT ck_public_app_access_policies_signed_in;
ALTER TABLE public_app_access_policies ADD CONSTRAINT ck_public_app_access_policies_signed_in
    CHECK (mode IN ('link', 'guest_link') OR (issuer IS NOT NULL
        AND jsonb_array_length(audiences) > 0 AND jsonb_array_length(algorithms) > 0 AND (
        (key_source = 'jwks_url' AND jwks_url IS NOT NULL)
        OR (key_source = 'jwks' AND jwks IS NOT NULL)
        OR (key_source = 'shared_secret' AND shared_secret_encrypted IS NOT NULL))));

-- The caller's own keys, for the app that renders audiences. The grant tables
-- refuse every request-role read, so this definer function answers only for the
-- principal the transaction is stamped as, and only inside that principal's tenant.
CREATE FUNCTION lodge_viewer_access_keys(p_project uuid)
RETURNS TABLE (
    dimension_key text, dimension_name text, dimension_kind text,
    key_value text, key_name text, whole_dimension boolean
)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    project_tenant uuid;
BEGIN
    IF p_project IS NULL OR NOT public.lodge_has_access_principal() THEN
        RETURN;
    END IF;
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    IF NOT FOUND OR (tenant IS NOT NULL AND project_tenant IS NOT NULL
                     AND project_tenant IS DISTINCT FROM tenant) THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT d.key, d.name, d.kind, k.value, k.name, g.key_id IS NULL
    FROM public.access_principal_grants g
    JOIN public.access_dimensions d ON d.id = coalesce(g.dimension_id,
        (SELECT ak.dimension_id FROM public.access_keys ak WHERE ak.id = g.key_id))
    LEFT JOIN public.access_keys k ON k.id = g.key_id
    WHERE g.project_id = p_project
      AND g.principal_kind = NULLIF(current_setting('lodge.principal_kind', true), '')
      AND g.principal_id = NULLIF(current_setting('lodge.principal_id', true), '')
    ORDER BY d.key, k.value;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_viewer_access_keys(uuid) FROM PUBLIC;

-- A viewer may learn only their own verified record links. Entity payloads
-- are subsequently loaded through ordinary viewer RLS.
CREATE FUNCTION lodge_viewer_linked_records(p_project uuid)
RETURNS TABLE(entity_id uuid) LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT l.entity_id FROM public.access_principal_links l
    JOIN public.projects p ON p.id=l.project_id
    WHERE l.project_id=p_project
      AND p.tenant_id IS NOT DISTINCT FROM
          nullif(current_setting('lodge.tenant_id', true), '')::uuid
      AND l.tenant_id IS NOT DISTINCT FROM p.tenant_id
      AND l.principal_kind IN ('user', 'guest')
      AND l.principal_kind=current_setting('lodge.principal_kind', true)
      AND l.principal_id=current_setting('lodge.principal_id', true)
    ORDER BY l.entity_id
$fn$;
REVOKE ALL ON FUNCTION lodge_viewer_linked_records(uuid) FROM PUBLIC;

ALTER TABLE public_app_publications ADD COLUMN tiles jsonb NOT NULL DEFAULT '{}'::jsonb;

-- Whether any record of the project carries an access requirement. A response
-- cache that stores one reader's bytes for another must refuse such a project.
CREATE FUNCTION lodge_project_has_access_tuples(p_project uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    project_tenant uuid;
BEGIN
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    IF NOT FOUND OR (tenant IS NOT NULL AND project_tenant IS NOT NULL
                     AND project_tenant IS DISTINCT FROM tenant) THEN
        RETURN false;
    END IF;
    RETURN EXISTS (SELECT 1 FROM public.access_tuples t WHERE t.project_id = p_project);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_project_has_access_tuples(uuid) FROM PUBLIC;


-- This bootstrap answers one boolean for a verified publication binding. It
-- intentionally ignores the workspace's access tuple: credential verification
-- must happen before viewer-scoped RLS decides whether the app may be opened.
CREATE FUNCTION lodge_public_app_binding_is_live(p_publication uuid, p_digest text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.public_app_publications p
        JOIN public.app_workspaces w ON w.id = p.app_workspace_id
        WHERE p.id = p_publication AND p.token_hash = p_digest AND p.revoked_at IS NULL
          AND w.archived_at IS NULL AND w.project_branch_id IS NULL
          AND w.project_id = p.project_id AND w.tenant_id IS NOT DISTINCT FROM p.tenant_id
    )
$fn$;
REVOKE ALL ON FUNCTION lodge_public_app_binding_is_live(uuid, text) FROM PUBLIC;
