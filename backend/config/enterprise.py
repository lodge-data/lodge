import uuid
from typing import Final, Literal, Optional

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

DEPLOYMENT_PLAN_BUSINESS: Final = "business"
DEPLOYMENT_PLAN_ENTERPRISE: Final = "enterprise"
# The Business plan's marketed seat count ("Up to 20 users"). Enforced
# deployment-wide in backend.modules.tenants.limits regardless of any
# per-tenant quota override.
BUSINESS_PLAN_MAX_USERS = 20


class EnterpriseSettings(BaseModel):
    # Aggregate limits across every tenant in this deployment. An empty
    # policy enables measurement without imposing allowances.
    deployment_resource_limits: dict[str, object] | None = None
    default_tenant_resource_limits: dict[str, object] | None = None
    default_tenant_ai_funding: dict[str, object] | None = None

    # Public self-serve signup. Disabled by default so private/customer
    # deployments never expose an unauthenticated provisioning surface merely
    # by upgrading. A managed SaaS deployment enables it only after configuring
    # platform email, tenant-scoped object storage, metering, and Stripe (the
    # card is saved in Checkout and the webhook provisions the workspace); the
    # route verifies those prerequisites again. The plans are in
    # ``backend.modules.metering.presets``.
    self_serve_enabled: bool = False
    # Starting use cases offered at signup: use-case key -> id of a Lodge-owned
    # template project. Choosing one copies that project's definition (types,
    # mappings, pipelines, operations, app) and the data a person put into it
    # (files, documents, table rows, hand-asserted records) into the new
    # workspace. A connector's table is copied frozen, with the rows the
    # connector last wrote; connectors themselves are never copied. Empty
    # offers only the empty "First project".
    self_serve_use_case_templates: dict[str, uuid.UUID] = Field(default_factory=dict)
    # The starting use case chosen for a person an AI app (Claude, ChatGPT,
    # Cursor) sends to sign up. Must be a key of the templates above; empty or
    # unknown leaves the choice to the person on the signup page.
    self_serve_agent_signup_use_case: str = Field(default="", max_length=64)
    # Model compute a copied use case gets when it runs a trained model on
    # Lodge's Azure ML (micro-USD). Runs are also metered as compute.
    self_serve_model_compute_monthly_budget_microusd: int = Field(default=1_000_000, ge=0)
    self_serve_model_compute_per_run_limit_microusd: int = Field(default=100_000, ge=0)
    self_serve_signup_token_ttl_hours: int = Field(default=168, ge=1, le=168)
    self_serve_signup_requests_per_hour_ip: int = Field(default=5, ge=1, le=100)
    self_serve_signup_requests_per_day_email: int = Field(default=3, ge=1, le=20)
    # Starting Continue with Google or Microsoft keeps state server-side, so
    # each start is limited per IP. Existing accounts sign in through it too,
    # hence a wider limit than the signups it can lead to.
    self_serve_external_authorize_requests_per_hour_ip: int = Field(default=60, ge=1, le=1000)
    # The signup page reads the template list on every visit, and each free
    # tool's "Make this yours" lands there. A visitor who tries several tools
    # must still see their template, so the read gets its own, wider limit.
    self_serve_use_case_list_requests_per_hour_ip: int = Field(default=120, ge=1, le=1000)
    self_serve_signup_public_url: str = "https://lodgelabs.ai/signup.html"

    # Stripe stores self-serve cards and charges monthly invoices that Lodge
    # rates itself (backend.modules.billing). Unset disables Stripe charging:
    # month close then leaves invoices for an operator, and the webhook refuses.
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    # Stripe price ids of the platform fee (``backend.modules.billing.plans``).
    stripe_price_starter_month: str = ""
    stripe_price_starter_year: str = ""
    stripe_price_growth_month: str = ""
    stripe_price_growth_year: str = ""

    @field_validator("self_serve_use_case_templates")
    @classmethod
    def _validate_use_case_keys(cls, value: dict[str, uuid.UUID]) -> dict[str, uuid.UUID]:
        import re

        for key in value:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", key):
                raise ValueError(
                    "self_serve_use_case_templates keys must be lowercase letters, digits "
                    "and hyphens, at most 64 characters"
                )
        return value

    @field_validator("self_serve_signup_public_url")
    @classmethod
    def _validate_self_serve_signup_public_url(cls, value: str) -> str:
        from urllib.parse import urlparse

        normalized = value.strip()
        try:
            HttpUrl(normalized)
        except ValueError as exc:
            raise ValueError("self_serve_signup_public_url must be an absolute HTTPS URL") from exc
        parsed = urlparse(normalized)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("self_serve_signup_public_url must be an absolute HTTPS URL")
        return normalized

    # Commercial plan for this deployment. Business installs never get
    # the Enterprise add-on surfaces (SSO/SAML/SCIM/LDAP, audit
    # destinations, Lodge-AI scoring backends) and are capped at
    # BUSINESS_PLAN_MAX_USERS seats. Feature gating derives from this
    # at read time in backend.enterprise.entitlements, so no env
    # combination can re-enable a gated surface; the validator below
    # only normalizes the seat cap. Defaults to enterprise so existing
    # deployments keep their configured behavior.
    deployment_plan: Literal["business", "enterprise"] = DEPLOYMENT_PLAN_ENTERPRISE

    # Managed-deployment capacity caps. ``None`` means unlimited.
    # Tenant settings_json can override user/project defaults;
    # deployment_max_tenants and default_max_storage_gb are enforced at
    # the instance/object-storage layer.
    deployment_max_tenants: Optional[int] = Field(default=None, ge=0)
    # Deployment-wide active-user ceiling, enforced across all tenants
    # (and tenantless users) in backend.modules.tenants.limits. The
    # Business plan clamps this to BUSINESS_PLAN_MAX_USERS.
    deployment_max_users: Optional[int] = Field(default=None, ge=0)
    default_max_users: Optional[int] = Field(default=None, ge=0)
    default_max_projects: Optional[int] = Field(default=None, ge=0)
    default_max_storage_gb: Optional[int] = Field(default=None, ge=0)

    # Commercial add-on entitlements for managed deployments. These are
    # separate from feature configuration: an IdP/client/token can be
    # present, but the runtime still refuses the surface unless the
    # deployment is entitled to it.
    entitlement_sso_enabled: bool = False
    entitlement_scim_enabled: bool = False
    entitlement_ldap_enabled: bool = False

    @model_validator(mode="after")
    def _apply_deployment_plan(self) -> "EnterpriseSettings":
        """Clamp the deployment seat cap to the Business plan ceiling.

        Runs on the composed Settings object, so env vars, .env, and
        explicit constructor kwargs are all subject to it. Feature
        entitlements are derived at read time (see
        backend.enterprise.entitlements), not mutated here.
        """
        if self.deployment_plan != DEPLOYMENT_PLAN_BUSINESS:
            return self
        if self.deployment_max_users is None:
            self.deployment_max_users = BUSINESS_PLAN_MAX_USERS
        else:
            self.deployment_max_users = min(self.deployment_max_users, BUSINESS_PLAN_MAX_USERS)
        return self

    # Platform-level transactional email sender for auth/onboarding
    # mail (password-setup invites). Used as the fallback when the
    # user's tenant has no Resend integration configured. Dev/demo
    # stacks leave these unset: with no tenant config and no platform
    # sender, onboarding falls back to the copy-the-link flow and no
    # email is ever sent.
    platform_email_api_key: str = ""
    platform_email_from_address: str = ""
    platform_email_reply_to: str = ""

    # First-admin bootstrap for fresh deployments. When set and NO
    # active admin user exists, startup creates this user as a system
    # admin (no tenant scope, no password) and logs a one-time
    # password-setup URL for the operator. Idempotent; never touches a
    # deployment that already has an admin.
    bootstrap_admin_email: str = ""

    # Private Lodge operator plane. This is intentionally separate from
    # tenant/deployment admin so customer admins never see founder-only
    # crawl-lake controls unless this server is explicitly deployed as
    # Lodge's internal control plane.
    internal_control_plane_enabled: bool = False

    # Managed SaaS operator console. JSON list of deployments that this
    # private Lodge instance should monitor, for example:
    # [{"slug":"acme","name":"Acme Ops","base_url":"https://ops.example.com"}]
    # Empty = fall back to frontend_url when configured.
    managed_deployments_json: str = ""
    managed_deployments_sentry_url: str = ""
    managed_deployments_grafana_url: str = ""
    managed_deployments_uptime_url: str = ""
    managed_deployments_status_url: str = ""

    @field_validator(
        "managed_deployments_sentry_url",
        "managed_deployments_grafana_url",
        "managed_deployments_uptime_url",
        "managed_deployments_status_url",
    )
    @classmethod
    def _validate_managed_deployment_link(cls, v: str) -> str:
        """Validate external operator links before the admin UI renders them."""
        v = (v or "").strip()
        if not v:
            return v
        from urllib.parse import urlparse

        parsed = urlparse(v)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(
                f"managed deployment links must be http(s) URLs, got scheme {parsed.scheme!r}"
            )
        if not parsed.hostname:
            raise ValueError("managed deployment links must include a host")
        if parsed.username or parsed.password:
            raise ValueError("managed deployment links must not embed credentials")
        return v

    # Scheduled tenant-export dispatcher tick. Each tenant's individual
    # cron is consulted on every tick so hourly tenant schedules do not
    # wedge the scheduler thread on odd-minute cron boundaries.
    scheduled_tenant_exports_enabled: bool = True
    scheduled_tenant_exports_cron: str = "*/15 * * * *"
    # Fernet key for at-rest encryption of every tenant export
    # archive. When empty, the export endpoints + dispatcher refuse
    # to run — exports of multi-tenant data must never land
    # unencrypted on shared storage. Generate via
    # ``python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"``.
    tenant_export_encryption_key: str = ""
    # Object-storage prefix under which encrypted exports are
    # written. The runner places each archive at
    # ``{prefix}/{tenant_id}/{started_at}.zip.fernet``.
    tenant_export_storage_prefix: str = "tenant-exports"
    # Hard cap on retention_days that the schedule API will accept.
    # Operators wanting longer retention should off-load the
    # archives to cold storage and lower the in-Lodge window.
    tenant_export_max_retention_days: int = 3650
    # Hard caps the L08 validator enforces on each archive it
    # decrypts + opens. Lodge produces archives well below these,
    # but the threat model includes object-storage tampering — an
    # operator with bucket write but no key, or a compromised
    # storage backend, could replace a legitimate archive with a
    # ZIP bomb and OOM the api when validate() runs. Caps fail
    # fast at the corresponding gate instead.
    tenant_export_max_archive_bytes: int = 2 * 1024 * 1024 * 1024  # 2 GiB encrypted
    tenant_export_max_decrypted_bytes: int = 4 * 1024 * 1024 * 1024  # 4 GiB plaintext
    # Must exceed the exporter's table count; test_export_validator.py guards it.
    tenant_export_max_manifest_tables: int = 1024

    # Sign in with Microsoft: one multitenant Microsoft Entra app registration
    # that accepts work, school and personal Microsoft accounts and asks only
    # for User.Read. Both empty turns the button and its routes off. The
    # registration must emit the ``email`` and ``xms_edov`` optional claims in
    # the ID token (docs/auth/microsoft-sign-in.md).
    microsoft_signin_client_id: str = ""
    microsoft_signin_client_secret: str = ""

    # Sign in with Google: one OAuth client (type "Web application") in a Google
    # Cloud project, with ``{LODGE_FRONTEND_URL}/api/auth/google/callback`` as
    # its authorized redirect URI and only the openid, email and profile
    # scopes. Both empty turns the button and its routes off
    # (docs/auth/google-sign-in.md).
    google_signin_client_id: str = ""
    google_signin_client_secret: str = ""

    # Microsoft Marketplace fulfillment: a separate single-tenant Entra app
    # registration in Lodge's own directory. Lodge calls the SaaS Fulfillment
    # API as this app, and Microsoft's webhook calls carry a token issued to
    # it. Its tenant and client IDs are the ones entered in Partner Center's
    # Technical configuration. All three empty turns the landing page and the
    # webhook off. The landing page also needs Sign in with Microsoft.
    microsoft_marketplace_tenant_id: str = ""
    microsoft_marketplace_client_id: str = ""
    microsoft_marketplace_client_secret: str = ""

    # OIDC
    oidc_enabled: bool = False
    oidc_provider_url: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""
    oidc_scopes: str = "openid email profile"
    oidc_auto_create_users: bool = True
    # Email domain allowlist. Empty = allow all (defer to the IdP). When
    # set, the user's email must end in one of these domains or the
    # sign-in is rejected before any user record is created or updated.
    # Comparison is case-insensitive on the domain part.
    oidc_allowed_email_domains: list[str] = []
    # Google Workspace `hd` (hosted-domain) claim allowlist. Personal
    # Gmail accounts have no `hd` claim; Workspace accounts have
    # `hd=<workspace_domain>`. Set this to your Workspace domain(s) to
    # block personal accounts even when they're allowed by the IdP. Fails
    # closed: if configured but the IdP did not return an `hd` claim, the
    # sign-in is rejected.
    oidc_allowed_google_hd: list[str] = []
    # IdP group allowlist. Empty = no group restriction. When set, the
    # user must be a member of at least one of these groups (per the
    # claim named by ``oidc_groups_claim``) or the sign-in is rejected.
    # Group names are matched case-sensitively because they're IdP-
    # assigned identifiers, not user-typed text. Fails closed when the
    # IdP does not return the configured claim.
    oidc_allowed_groups: list[str] = []
    # IdP groups whose members are continuously granted admin privilege.
    # Empty = no role sync; admin is managed manually via /admin/users
    # (legacy behavior). When non-empty, every OIDC sign-in re-evaluates
    # is_admin from the user's group claim: members of any group in this
    # list are granted admin, non-members have admin revoked. Local-auth
    # users (e.g. the seeded admin@lodge.local) are not affected and
    # remain the operator's recovery anchor if the IdP mapping is wrong.
    # Reads from the same ``oidc_groups_claim`` as the allowlist; group
    # names are matched case-sensitively.
    oidc_admin_groups: list[str] = []
    # Defense-in-depth admit list. When true, OIDC sign-in is rejected
    # unless the user's email is either already provisioned (in
    # ``users``) or pre-approved via the ``pending_user_invitations``
    # table (managed by admins through ``/admin/invitations``). Useful
    # for tenants who want explicit control over who can sign in even
    # within a permitted email domain or IdP group. Independent of
    # ``oidc_auto_create_users`` — when both are off, only the
    # admin-created user table is consulted; when both are on, an
    # invitation is consumed on first sign-in to set the new user's
    # initial admin flag.
    oidc_require_invitation: bool = False
    # MFA enforcement via the OIDC ``amr`` (Authentication Methods
    # References) claim. When true, sign-in is rejected unless the IdP
    # asserts that one of ``oidc_required_amr_values`` was used to
    # authenticate. Most enterprise IdPs (Okta, Azure AD, Auth0,
    # Keycloak) emit ``"mfa"`` when their step-up policy fires; some
    # also emit ``"otp"``, ``"hwk"`` (hardware key), ``"swk"`` (software
    # key), or ``"face"`` / ``"fpt"`` for biometrics.
    oidc_require_mfa: bool = False
    # Acceptable AMR values for the MFA gate. Defaults to the common
    # strong set; tighten to ``["hwk"]`` to require a hardware key,
    # broaden to add biometric values for your IdP.
    oidc_required_amr_values: list[str] = [
        "mfa",
        "otp",
        "hwk",
        "swk",
        "kba",
        "face",
        "fpt",
    ]
    # SCIM 2.0 provisioning bearer token. Empty disables the
    # /scim/v2/* endpoints entirely. When set, every request must
    # carry ``Authorization: Bearer <this token>``. Generate a long
    # random value (e.g., ``openssl rand -hex 32``) and paste the same
    # value into both your IdP's SCIM connector config and this env
    # var. Independent of OIDC — an org may use OIDC for sign-in and
    # SCIM for lifecycle, or either alone, or both.
    scim_auth_token: str = ""
    # The claim name to read groups from. Defaults to ``groups`` which
    # is the convention for Okta, Auth0, and most generic OIDC IdPs.
    # Azure AD also uses ``groups`` but emits group object IDs (UUIDs),
    # so the allowlist must use the same UUIDs. Some IdPs namespace the
    # claim (e.g. Auth0 with custom rules: ``https://example.com/groups``)
    # — set this to the full claim name in that case. Single-string
    # values are normalized to a one-element list at read time.
    oidc_groups_claim: str = "groups"

    @field_validator(
        "oidc_allowed_email_domains",
        "oidc_allowed_google_hd",
        "oidc_allowed_groups",
        "oidc_admin_groups",
        "oidc_required_amr_values",
    )
    @classmethod
    def _reject_blank_only_allowlists(cls, v: list[str]) -> list[str]:
        # An accidental [""] silently filters to an empty allowlist
        # downstream, which would lock every user out with no
        # diagnostic. Catch it at config-load instead.
        if v and not any(entry.strip() for entry in v):
            raise ValueError(
                "OIDC allowlist contains only blank entries; remove the entries "
                "or unset the variable to allow all sign-ins"
            )
        return v

    @field_validator("oidc_groups_claim")
    @classmethod
    def _validate_oidc_groups_claim(cls, v: str) -> str:
        # Symmetric to the allowlist validator: a blank claim name would
        # dereference ``userinfo.get("")`` and reject every sign-in once
        # ``oidc_allowed_groups`` is populated. Fail fast at startup.
        if not v.strip():
            raise ValueError("oidc_groups_claim must be a non-empty string")
        return v

    # SAML 2.0 authentication (Phase 17.2)
    saml_enabled: bool = False
    # SP entity ID — must be a URI; typically the metadata URL.
    saml_sp_entity_id: str = ""
    # Override the base URL used for ACS and metadata URL construction.
    # Set this when running behind a reverse proxy that changes the Host header
    # (e.g. ``https://app.example.com``).  Omit the trailing slash.
    # When empty, URLs are derived from the incoming request's Host header.
    saml_sp_base_url: str = ""
    # IdP-provided values: entity ID, SSO redirect URL, and X.509 cert.
    saml_idp_entity_id: str = ""
    saml_idp_sso_url: str = ""
    # PEM certificate body, with or without -----BEGIN/END----- headers.
    saml_idp_certificate: str = ""
    # Optional SP certificate + private key for signed AuthnRequests.
    saml_sp_certificate: str = ""
    saml_sp_private_key: str = ""
    # Automatically provision users on first SAML sign-in.
    saml_auto_create_users: bool = True
    # When non-empty, only emails from these domains are allowed.
    saml_allowed_email_domains: list[str] = []
    # SAML attribute URNs/names for email and display name.
    # Defaults to the standard OIDs (mail + displayName); operators can
    # override for IdPs that use friendlier names (e.g. "mail", "displayName").
    saml_attr_email: str = "urn:oid:0.9.2342.19200300.100.1.3"
    saml_attr_display_name: str = "urn:oid:2.16.840.1.113730.3.1.241"
