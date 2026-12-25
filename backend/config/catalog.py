from pydantic import BaseModel, field_validator


class CatalogSettings(BaseModel):
    # ----- OpenLineage emission (PR 24.1) -----
    # Default OFF; flip to True after pointing
    # ``openlineage_endpoint`` at a Marquez / OpenLineage proxy /
    # DataHub Spark listener / generic HTTP collector. Disabled
    # mode still builds events for the admin preview endpoint —
    # only the network-side dispatch is gated on the flag.
    openlineage_enabled: bool = False
    # Collector base URL (no trailing slash). The emitter POSTs
    # OpenLineage RunEvents to ``<endpoint>/api/v1/lineage`` —
    # the canonical Marquez ingress path. Different collectors
    # may differ; the path is configurable on a per-deployment
    # basis via env override.
    openlineage_endpoint: str = ""
    # Namespace identifying THIS Lodge instance. Per the
    # OpenLineage spec: a stable string that distinguishes one
    # producer from another in a shared lineage graph (e.g.
    # `lodge.acme` vs `lodge.research`). Operators picks a
    # human-readable value at deploy time.
    openlineage_namespace: str = "lodge"
    # Producer URL — the spec mandates a URL that identifies
    # the SOFTWARE producing the events (not the deployment).
    # Default is the project repo URL. Operators usually leave
    # this alone.
    openlineage_producer: str = "https://github.com/lodge-data/lodge"
    # Optional bearer token for collectors that require auth
    # (Marquez behind nginx-basic-auth, DataHub with token-based
    # auth, etc.). Sent as ``Authorization: Bearer <key>``.
    openlineage_api_key: str = ""

    # ----- OAI-PMH harvester endpoint -----
    # Default ON because OAI-PMH is the canonical research-
    # repository discovery protocol — DSpace, BASE, OAIster,
    # CORE all expect to find it. Operators can disable with
    # ``LODGE_OAI_PMH_ENABLED=false`` if they don't want
    # crawlers indexing publications.
    oai_pmh_enabled: bool = True
    # Repository name that OAI-PMH ``Identify`` advertises.
    # Defaults to a generic value; operators set this to their
    # institution's full repository name (e.g. "Acme University
    # Research Repository").
    oai_pmh_repository_name: str = "Lodge Research Repository"
    # Admin contact email surfaced in ``Identify`` so harvesters
    # can reach a human. Empty string emits no
    # ``adminEmail`` element (legal per spec but unfriendly to
    # registries — operators should populate this).
    oai_pmh_admin_email: str = ""

    # ----- DataHub catalog push -----
    # Off by default. Institutional deployments running DataHub
    # (LinkedIn open-source data catalog, now Acryl) flip this
    # ``LODGE_DATAHUB_ENABLED=true`` and set the GMS URL of
    # their DataHub backend; Lodge pushes
    # ``MetadataChangeProposal`` payloads describing each
    # ``visibility=='org'`` publication into the DataHub
    # catalog so dataset search hits both stores.
    datahub_enabled: bool = False
    # GMS (DataHub backend) base URL. The pusher appends
    # ``/aspects?action=ingestProposal``; ``http://datahub-gms:8080``
    # for self-hosted, ``https://acme.acryl.io/api/gms`` for
    # Acryl Cloud.
    datahub_gms_url: str = ""
    # Personal access token for DataHub. Acryl Cloud requires
    # one; self-hosted often runs without auth (and leaves
    # this empty) on a private network.
    datahub_token: str = ""
    # Environment label baked into the URN. DataHub URNs follow
    # the form ``urn:li:dataset:(<platform>,<name>,<env>)`` —
    # ``PROD`` is the canonical default; operators on staging
    # deployments use ``DEV`` or ``CORP``.
    datahub_env: str = "PROD"
    # Platform name DataHub uses for grouping. Operators on a
    # shared DataHub instance pick a name unique to this
    # Lodge deployment so URNs disambiguate.
    datahub_platform_name: str = "lodge"

    # ----- OpenMetadata catalog push -----
    # Off by default. Institutional deployments running
    # OpenMetadata (Collate / Apache 2.0) flip
    # ``LODGE_OPENMETADATA_ENABLED=true`` and set
    # ``LODGE_OPENMETADATA_URL`` to their OpenMetadata API
    # base; Lodge pushes a ``Container`` entity per
    # ``visibility=='org'`` publication.
    openmetadata_enabled: bool = False
    # OpenMetadata API base URL. The pusher appends
    # ``/api/v1/containers``; ``http://openmetadata-server:8585/api``
    # for self-hosted.
    openmetadata_url: str = ""
    # JWT token for OpenMetadata. Newer OpenMetadata releases
    # require auth; sent as ``Authorization: Bearer <jwt>``.
    openmetadata_jwt: str = ""
    # Storage-service name OpenMetadata uses to scope the
    # Container's fully-qualified name. Operators on a shared
    # OpenMetadata pick a unique value per Lodge deployment.
    openmetadata_service_name: str = "lodge"

    @field_validator("openmetadata_url")
    @classmethod
    def _validate_openmetadata_url(cls, v: str) -> str:
        """Same SSRF + credential-leak posture as PR 24.3's
        DataHub validator: http/https only, no private-IP
        literals, NO userinfo, NO query strings. The bearer
        token must travel via the Authorization header
        exclusively."""
        v = (v or "").strip()
        if not v:
            return v
        import ipaddress
        from urllib.parse import urlparse

        parsed = urlparse(v)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(
                f"openmetadata_url must be an http(s) URL, got scheme {parsed.scheme!r}"
            )
        if not parsed.hostname:
            raise ValueError("openmetadata_url must include a host")
        if parsed.username or parsed.password:
            raise ValueError(
                "openmetadata_url must not embed userinfo "
                "credentials; use LODGE_OPENMETADATA_JWT instead"
            )
        if parsed.query:
            raise ValueError(
                "openmetadata_url must not include a query string; "
                "use LODGE_OPENMETADATA_JWT for authentication"
            )
        try:
            addr = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            pass
        else:
            if addr.is_private or addr.is_loopback or addr.is_link_local:
                raise ValueError(
                    f"openmetadata_url host is a private/loopback/"
                    f"link-local address ({addr}); public HTTP(S) "
                    "endpoints only"
                )
        return v.rstrip("/")

    @field_validator("datahub_gms_url")
    @classmethod
    def _validate_datahub_gms_url(cls, v: str) -> str:
        """Same SSRF posture applied to every operator URL in
        this codebase: http/https only, no IP literals in the
        private/loopback/link-local ranges.

        DNS names pass through here; if the operator points at
        ``datahub-gms.internal`` and DNS later resolves it to a
        private RFC1918 address, the pusher happens to POST
        there. That's accepted: the operator owns the env var
        AND the DNS record. The literal-IP block closes the
        most common misconfiguration vector.

        Userinfo + query strings are REJECTED. DataHub uses a
        bearer token via the Authorization header, never via
        URL credentials. Allowing ``https://x:y@host/`` or
        ``https://host?token=y`` would let the secret leak
        into the admin preview response (PR 24.3 /security
        review).
        """
        v = (v or "").strip()
        if not v:
            return v
        import ipaddress
        from urllib.parse import urlparse

        parsed = urlparse(v)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(
                f"datahub_gms_url must be an http(s) URL, got scheme {parsed.scheme!r}"
            )
        if not parsed.hostname:
            raise ValueError("datahub_gms_url must include a host")
        if parsed.username or parsed.password:
            raise ValueError(
                "datahub_gms_url must not embed userinfo "
                "credentials; use LODGE_DATAHUB_TOKEN instead"
            )
        if parsed.query:
            raise ValueError(
                "datahub_gms_url must not include a query string; "
                "use LODGE_DATAHUB_TOKEN for authentication"
            )
        try:
            addr = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            pass
        else:
            if addr.is_private or addr.is_loopback or addr.is_link_local:
                raise ValueError(
                    f"datahub_gms_url host is a private/loopback/"
                    f"link-local address ({addr}); public HTTP(S) "
                    "endpoints only"
                )
        return v.rstrip("/")

    @field_validator("openlineage_endpoint")
    @classmethod
    def _validate_openlineage_endpoint(cls, v: str) -> str:
        """Reject schemes outside http(s) AND private/loopback IP
        literals at config-load time. Matches the SSRF posture
        applied to webhook subscription URLs + alert
        channels — without it, a misconfigured
        env var pointing at ``http://169.254.169.254/`` would
        let the emitter ship every materialization to AWS IMDS,
        which is both a credential-leak path AND an internal-
        network probe pivot.

        DNS names pass through here; if the operator points at
        ``marquez.internal`` and the DNS later resolves to
        a private RFC1918 address, the emitter happens to POST
        there. That's accepted: the operator owns the env var
        AND the DNS record. The literal-IP block closes the
        most common misconfiguration vector.
        """
        v = (v or "").strip()
        if not v:
            return v
        import ipaddress
        from urllib.parse import urlparse

        parsed = urlparse(v)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(
                f"openlineage_endpoint must be an http(s) URL, got scheme {parsed.scheme!r}"
            )
        if not parsed.hostname:
            raise ValueError("openlineage_endpoint must include a host")
        try:
            addr = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            # Not a literal IP; DNS name. Pass through.
            pass
        else:
            if addr.is_private or addr.is_loopback or addr.is_link_local:
                raise ValueError(
                    f"openlineage_endpoint host is a private/loopback/"
                    f"link-local address ({addr}); public HTTP(S) "
                    "endpoints only"
                )
        # Strip trailing slash so the emitter's path append is
        # idempotent.
        return v.rstrip("/")
