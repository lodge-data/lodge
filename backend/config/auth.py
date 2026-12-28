from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

_SAFE_JWT_ALGORITHMS = {"HS256", "HS384", "HS512"}

# Minimum acceptable length for ``secret_key``. 32 bytes (256 bits)
# is the lower bound for HS256/384/512 to remain collision-resistant
# against brute-force and matches what production-grade JWT setups use.
_SECRET_KEY_MIN_LENGTH = 32

# Default values + well-known dev placeholders that must never reach a
# production-shaped deploy. Signing JWTs against any of these is
# forgeable in seconds — the validator rejects them unconditionally,
# even in ``debug=True`` mode, because a misconfigured staging or
# VPN-exposed dev box is otherwise indistinguishable from prod from
# the attacker's perspective.
_KNOWN_WEAK_SECRET_KEYS = frozenset(
    {
        "",
        "change-me-in-production",
        "dev-only-not-for-production",
        # The core Compose stack's former default, published with the file.
        "lodge-core-local-dev-secret-rotate-before-production-use",
    }
)


def _graphical_signing_key(value: str) -> str:
    import unicodedata

    normalized = unicodedata.normalize("NFKC", value)
    return "".join(ch for ch in normalized if unicodedata.category(ch)[0] not in ("C", "Z"))


class CoreSettings(BaseModel):
    app_name: str = "Lodge"
    # Semver for the HTTP API surface. Bump MAJOR on a
    # backward-incompatible change to request/response shapes,
    # MINOR on additive changes (new endpoint, new optional
    # field), PATCH on internal-only changes. The committed
    # docs/openapi.json snapshot is regenerated alongside any
    # version bump.
    api_version: str = "1.8.0"
    # Deployed git commit, baked into images by scripts/deploy/auto_deploy.sh
    # (--build-arg GIT_SHA -> env LODGE_GIT_SHA). Empty on dev stacks.
    # Exposed only on the authenticated /api/admin/build-info endpoint;
    # the public /api/status deliberately strips versions.
    git_sha: str = ""
    debug: bool = False

    # Server
    host: str = "0.0.0.0"  # nosec B104 -- intentional for Docker containers
    port: int = 8000

    # Database
    database_url: str = "postgresql://lodge:lodge@localhost:5432/lodge"
    # The table owner, used only to run migrations. The runtime connects with
    # ``database_url``, which on an RLS-enforcing deployment is a non-owner
    # role subject to row-level security; owners bypass non-forced policies.
    # Empty means "same as database_url" (deployments without a separate role).
    database_migration_url: str = ""
    database_echo: bool = False
    database_pool_size: int = 10
    database_max_overflow: int = 20
    # Seconds a request waits for a pooled connection before failing. A wait
    # longer than this is an outage, not latency; failing sooner frees the
    # waiting thread.
    database_pool_timeout: float = 10.0
    # The API's pool for authentication, admission and metering
    # (``get_control_session``). Transactions are milliseconds long, but a
    # request makes several, so it matches the production request pool.
    database_control_pool_size: int = 5
    database_control_max_overflow: int = 5
    database_control_pool_timeout: float = 10.0

    # Auth / JWT
    secret_key: str = ""
    # Optional purpose-specific key for login, MFA, and WebAuthn JWTs.
    # When unset, auth remains backward-compatible with deployments that
    # historically used ``secret_key`` for every signing purpose.
    auth_signing_key: str | None = None
    jwt_algorithm: str = "HS256"

    @field_validator("jwt_algorithm")
    @classmethod
    def _validate_jwt_algorithm(cls, v: str) -> str:
        if v not in _SAFE_JWT_ALGORITHMS:
            raise ValueError(
                f"jwt_algorithm must be one of {sorted(_SAFE_JWT_ALGORITHMS)}, got {v!r}"
            )
        return v

    @field_validator("secret_key")
    @classmethod
    def _validate_secret_key(cls, v: str) -> str:
        # Runs at ``Settings()`` instantiation, before any token is
        # signed. The previous lifespan-only guard at
        # ``backend.main.lifespan`` was gated on ``debug=False`` —
        # leaving a staging or VPN-exposed dev box with ``debug=True``
        # and an empty key happily issuing JWTs signed with ``""``,
        # which is forgeable in seconds. This validator is
        # unconditional: every Settings load (api, worker, scheduler,
        # CLI tool, alembic) refuses to start without a real key.
        #
        # Strip non-graphical Unicode before the weak-key + length
        # checks so a key made entirely of invisible codepoints (zero-
        # width space, NBSP, BOM, control chars) doesn't sneak past:
        # exact-match against the frozenset would fail and ``len(v) >=
        # 32`` would succeed, even though the key has zero entropy.
        # ``unicodedata.category`` starts with ``C`` for Control /
        # Format / Surrogate / Other-not-assigned and ``Z`` for every
        # whitespace separator class — filtering those leaves only
        # codepoints that contribute real bytes of entropy.
        graphical = _graphical_signing_key(v)
        if graphical in _KNOWN_WEAK_SECRET_KEYS:
            raise ValueError(
                "LODGE_SECRET_KEY must be set to a strong random "
                "value. Empty and published placeholder values are "
                "rejected."
            )
        if len(graphical) < _SECRET_KEY_MIN_LENGTH:
            raise ValueError(
                f"LODGE_SECRET_KEY must contain at least "
                f"{_SECRET_KEY_MIN_LENGTH} graphical characters; got "
                f"{len(graphical)} after Unicode normalization "
                "(invisible/whitespace codepoints don't count as "
                "entropy). Generate one with: "
                "python -c 'import secrets; print(secrets.token_urlsafe(48))'"
            )
        return v

    @field_validator("auth_signing_key")
    @classmethod
    def _validate_auth_signing_key(cls, v: str | None) -> str | None:
        if v is None:
            return None

        graphical = _graphical_signing_key(v)
        if graphical in _KNOWN_WEAK_SECRET_KEYS:
            raise ValueError("LODGE_AUTH_SIGNING_KEY must be set to a strong random value.")
        if len(graphical) < _SECRET_KEY_MIN_LENGTH:
            raise ValueError(
                "LODGE_AUTH_SIGNING_KEY must contain at least "
                f"{_SECRET_KEY_MIN_LENGTH} graphical characters; got "
                f"{len(graphical)} after Unicode normalization."
            )
        return v

    @model_validator(mode="after")
    def _auth_signing_key_must_be_distinct(self) -> "CoreSettings":
        if self.auth_signing_key is not None and self.auth_signing_key == self.secret_key:
            raise ValueError("LODGE_AUTH_SIGNING_KEY must differ from LODGE_SECRET_KEY.")
        return self

    @property
    def effective_auth_signing_key(self) -> str:
        """Return the dedicated auth key, or the legacy key before cutover."""

        return self.auth_signing_key or self.secret_key

    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    cookie_secure: bool = True
    cookie_domain: str = ""
    cookie_samesite: str = "strict"
    # When True, local-auth administrators must enroll TOTP or a passkey
    # before calling non-auth API routes. OIDC/SAML admins enforce MFA at
    # the identity provider via ``LODGE_OIDC_REQUIRE_MFA``.
    admin_require_mfa: bool = False

    # When True, the public branding endpoint honors
    # the ``X-Forwarded-Host`` header for tenant resolution.
    # Default False because XFH is client-controlled in any
    # deployment where the app is reachable without an ingress
    # that strips/rewrites the header (local dev, direct IP
    # exposure). An attacker with direct app access could
    # otherwise spoof XFH to serve a victim tenant's public
    # branding (display_name, logo, colors) — bounded blast
    # radius (the data is publicly observable per-slug anyway)
    # but a defense-in-depth opt-in matches uvicorn's
    # ``--proxy-headers`` posture. Operators behind nginx /
    # ingress that REWRITE Host (vs pass-through) flip this to
    # True so Host-based resolution still works.
    trust_proxy_headers: bool = False

    # Admit ``.localhost`` and ``.test`` tenant custom domains, for local
    # end-to-end runs of the custom-domain flow (browsers resolve
    # ``*.localhost`` to loopback). Verification still needs a public DNS TXT
    # record, which cannot exist for these names, so the flag grants nothing
    # on a public deployment.
    custom_domains_allow_local_tlds: bool = False

    # The hostname a tenant points its custom domain's CNAME at, shown in the
    # custom-domains admin page. Empty means the host of LODGE_FRONTEND_URL.
    custom_domain_routing_target: str = ""

    # Base domain for self-serve hosted app subdomains (e.g. ``lodge.ac`` so
    # an app can claim ``my-app.lodge.ac``). Empty disables self-serve
    # subdomains on deployments without a wildcard DNS zone.
    public_app_subdomain_base: str = ""

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = 1536

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Realtime collaboration. FastAPI mints short-lived scoped tokens;
    # the Hocuspocus sidecar consumes them during the WebSocket
    # handshake.
    # ``same-origin`` derives ws(s)://<request-host>/realtime-collab for each
    # browser session. Production deployments behind Lodge's bundled nginx
    # should use it so aliases and tenant custom domains cannot inherit a
    # different customer's hostname from one global environment value.
    realtime_hocuspocus_ws_url: str = "ws://localhost:1234"
    realtime_hocuspocus_health_url: str = "http://localhost:1234/health"
    # Set only where no gateway routes /realtime-collab, as in the core Compose
    # stack: the API then forwards that path to this ws:// address itself.
    realtime_proxy_url: str = ""
    realtime_session_ttl_seconds: int = 300
    realtime_service_token: str = Field(default="", repr=False)

    malware_scan_required: bool = False
    malware_scan_url: str = ""
    malware_scan_token: str = Field(default="", repr=False)
    # Defender scans plaintext in a separate private Blob container before
    # application encryption. The ordinary object container remains encrypted.
    malware_large_file_backend: Literal["disabled", "azure_defender"] = "disabled"
    malware_scan_azure_container: str = "lodge-malware-quarantine"
    malware_scan_timeout_seconds: int = Field(default=10_800, ge=60, le=14_400)

    @field_validator("realtime_hocuspocus_ws_url")
    @classmethod
    def _validate_realtime_hocuspocus_ws_url(cls, v: str) -> str:
        """Validate the browser-facing collaboration WebSocket URL.

        This value is returned directly to the SPA by
        ``POST /api/realtime/sessions``. It is not an internal Docker
        service URL: the user's browser must be able to open it under
        the production CSP. Plain ``ws://`` only works for loopback dev
        and is blocked by HTTPS/mixed-content policy and by the bundled
        nginx ``connect-src 'self' https: wss:`` header.
        """
        v = (v or "").strip()
        if not v:
            raise ValueError("realtime_hocuspocus_ws_url must be set")
        if v == "same-origin":
            return v

        from urllib.parse import urlparse

        parsed = urlparse(v)
        if parsed.scheme not in {"ws", "wss"}:
            raise ValueError(
                "realtime_hocuspocus_ws_url must be 'same-origin', use ws:// for local "
                f"loopback development, or use wss:// for production; got {parsed.scheme!r}"
            )
        if not parsed.hostname:
            raise ValueError("realtime_hocuspocus_ws_url must include a host")
        if parsed.username or parsed.password:
            raise ValueError("realtime_hocuspocus_ws_url must not embed credentials")
        if parsed.query or parsed.fragment:
            raise ValueError(
                "realtime_hocuspocus_ws_url must not include query strings or fragments"
            )

        if parsed.scheme == "ws":
            import ipaddress

            hostname = parsed.hostname.lower()
            is_loopback_name = hostname in {"localhost", "127.0.0.1", "::1"}
            try:
                addr = ipaddress.ip_address(hostname)
            except ValueError:
                is_loopback_ip = False
            else:
                is_loopback_ip = addr.is_loopback

            if not (is_loopback_name or is_loopback_ip):
                raise ValueError(
                    "realtime_hocuspocus_ws_url uses plain ws:// for a non-loopback "
                    "host. Production browsers served over HTTPS will block this "
                    "under mixed-content rules and the bundled CSP "
                    "`connect-src 'self' https: wss:`. Set "
                    "LODGE_REALTIME_HOCUSPOCUS_WS_URL to "
                    "wss://<your-domain>/realtime-collab."
                )

        return v.rstrip("/")

    @field_validator("realtime_hocuspocus_health_url")
    @classmethod
    def _validate_realtime_hocuspocus_health_url(cls, v: str) -> str:
        """Validate the server-side Hocuspocus health probe URL."""
        v = (v or "").strip()
        if not v:
            raise ValueError("realtime_hocuspocus_health_url must be set")

        from urllib.parse import urlparse

        parsed = urlparse(v)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(
                "realtime_hocuspocus_health_url must use http:// or https://, "
                f"got {parsed.scheme!r}"
            )
        if not parsed.hostname:
            raise ValueError("realtime_hocuspocus_health_url must include a host")
        if parsed.username or parsed.password:
            raise ValueError("realtime_hocuspocus_health_url must not embed credentials")
        if parsed.query or parsed.fragment:
            raise ValueError(
                "realtime_hocuspocus_health_url must not include query strings or fragments"
            )

        return v.rstrip("/")
