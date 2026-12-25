from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser

router = APIRouter()


@router.get("/config")
def get_config(
    _admin: AuthUser = Depends(require_system_admin),
) -> dict:
    """Return runtime config: read-only system info + editable user settings.

    Editable values come from the in-process settings object after
    refreshing DB-stored overrides. The refresh matters in multi-worker
    deployments: a PATCH updates the worker that handled the write, but
    the next GET may land on a different worker. Secrets are masked for
    display.
    """
    from backend.config import settings
    from backend.core.enterprise_hooks import (
        ldap_entitled,
        oidc_available,
        saml_available,
        scim_available,
        scim_entitled,
        sso_entitled,
    )
    from backend.core.settings.store import (
        MUTABLE_KEYS,
        SECRET_KEYS,
        get_current_values,
        load_overrides,
        mask_secret,
    )

    editable: list[dict] = []
    with get_session() as session:
        load_overrides(session)
        from backend.modules.metering.resources import resource_status

        resource_usage = resource_status(session, None)
    current = get_current_values()
    for key in MUTABLE_KEYS:
        raw_value = current.get(key)
        is_secret = key in SECRET_KEYS
        editable.append(
            {
                "key": key,
                "value": mask_secret(raw_value) if is_secret else raw_value,
                "type": MUTABLE_KEYS[key].__name__,
                "secret": is_secret,
                "is_set": bool(raw_value) if is_secret else raw_value is not None,
            }
        )

    return {
        "system": {
            "app_name": settings.app_name,
            "debug": settings.debug,
            "database_pool_size": settings.database_pool_size,
            "host": settings.host,
            "port": settings.port,
        },
        "auth": {
            "deployment_plan": settings.deployment_plan,
            # Derived (plan-aware) values, so the Authentication page
            # shows what the runtime actually allows on a Business
            # deployment rather than the raw env flags.
            "entitlement_sso_enabled": sso_entitled(),
            "entitlement_scim_enabled": scim_entitled(),
            "entitlement_ldap_enabled": ldap_entitled(),
            "oidc_enabled": settings.oidc_enabled,
            "oidc_effective_enabled": oidc_available(),
            "oidc_provider_url": settings.oidc_provider_url,
            "oidc_auto_create_users": settings.oidc_auto_create_users,
            "oidc_allowed_email_domains": settings.oidc_allowed_email_domains,
            "oidc_allowed_google_hd": settings.oidc_allowed_google_hd,
            "oidc_allowed_groups": settings.oidc_allowed_groups,
            "oidc_admin_groups": settings.oidc_admin_groups,
            "oidc_groups_claim": settings.oidc_groups_claim,
            "oidc_require_invitation": settings.oidc_require_invitation,
            "oidc_require_mfa": settings.oidc_require_mfa,
            "oidc_required_amr_values": settings.oidc_required_amr_values,
            "auth_idle_timeout_minutes": settings.auth_idle_timeout_minutes,
            "saml_enabled": settings.saml_enabled,
            "saml_effective_enabled": saml_available(),
            "scim_enabled": bool(settings.scim_auth_token),
            "scim_effective_enabled": scim_available(),
        },
        "editable": editable,
        "resource_usage": resource_usage,
        "resource_readiness": {
            "tenant_storage": settings.object_storage_tenant_scoped,
            "realtime_service": bool(settings.realtime_service_token),
        },
    }


class ConfigUpdate(BaseModel):
    key: str
    value: Any | None = None


@router.patch("/config")
def update_config(
    body: ConfigUpdate,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> dict:
    """Update a single mutable config setting.

    Persists to the system_settings DB table and applies to the in-process
    settings object. Workers will pick up the change at the start of their
    next task via _refresh_settings().

    Model credentials are resolved at use time through the provider
    registry; this endpoint only persists the selected setting value.
    """
    from backend.core.settings.store import (
        MUTABLE_KEYS,
        OPENSEARCH_CLIENT_KEYS,
        SECRET_KEYS,
        mask_secret,
        set_setting,
    )

    if body.key not in MUTABLE_KEYS:
        raise HTTPException(
            status_code=400,
            detail=f"Setting '{body.key}' is not editable",
        )

    # Block metadata-host URLs before any DB write. Admin-only trust
    # stops the everyday user from pivoting, but a compromised admin
    # session (or an insider) should NOT be able to point the
    # OpenSearch client at 169.254.169.254 or metadata.google.internal
    # and have the next /admin/search/status call exfiltrate IAM
    # credentials.
    if body.key == "opensearch_url" and body.value:
        from backend.core.clients.search import validate_opensearch_url

        ok, reason = validate_opensearch_url(str(body.value))
        if not ok:
            raise HTTPException(
                status_code=400,
                detail=f"Rejected opensearch_url: {reason}",
            )

    if body.key == "web_search_default_provider":
        from backend.core.web_search import (
            WebSearchConfigurationError,
            normalize_web_search_provider,
        )

        try:
            normalize_web_search_provider(body.value)
        except WebSearchConfigurationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if body.key == "searxng_base_url" and body.value:
        from backend.core.web_search import (
            SearXNGWebSearcher,
            WebSearchConfigurationError,
        )

        try:
            SearXNGWebSearcher(base_url=str(body.value))
        except WebSearchConfigurationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if body.key == "otel_sample_ratio" and body.value is not None:
        try:
            sample_ratio = float(body.value)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail="otel_sample_ratio must be a number between 0 and 1",
            ) from exc
        if sample_ratio < 0 or sample_ratio > 1:
            raise HTTPException(
                status_code=400,
                detail="otel_sample_ratio must be between 0 and 1",
            )

    if body.key == "otel_trace_viewer_url" and body.value:
        from urllib.parse import urlparse

        parsed = urlparse(str(body.value))
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HTTPException(
                status_code=400,
                detail="otel_trace_viewer_url must be an http(s) URL with a host",
            )

    if body.key == "oidc_groups_claim" and not str(body.value or "").strip():
        raise HTTPException(
            status_code=400,
            detail="oidc_groups_claim must be a non-empty string",
        )

    with get_session() as session:
        resolved = None
        if body.key in ("agent_model", "openai_embedding_model") and body.value:
            from backend.core.llm.registry import resolve_credentials_for_model_id

            try:
                resolved = resolve_credentials_for_model_id(session, str(body.value))
            except RuntimeError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            applied = set_setting(session, body.key, body.value, updated_by=_admin.user_id)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # Drop the cached OpenSearch client so the worker that served
        # this PATCH rebuilds against the new URL / credentials flag on
        # its next request. Sibling uvicorn workers keep their stale
        # settings until the api container restarts — call that out in
        # the admin UI copy rather than pretend it's a live swap.
        if body.key in OPENSEARCH_CLIENT_KEYS:
            from backend.core.clients.search import reset_search_client

            reset_search_client()

        # Write-through for the model dropdowns: resolve the model's provider
        # and copy that provider's credentials into the legacy slots so the
        # research/extraction call sites keep working until they are refactored
        # to read the provider credentials directly.
        if body.key in ("agent_model", "openai_embedding_model") and applied:
            if resolved is not None:
                chosen, api_key, api_base = resolved
                if body.key == "agent_model":
                    if chosen.provider != "chatgpt_codex":
                        for legacy_key, legacy_value in (
                            ("agent_api_key", api_key),
                            ("agent_api_base", api_base),
                        ):
                            if legacy_value:
                                try:
                                    set_setting(
                                        session,
                                        legacy_key,
                                        legacy_value,
                                        updated_by=_admin.user_id,
                                    )
                                except ValueError:
                                    # New registry-routed installs no longer expose
                                    # legacy agent_* settings as mutable runtime config.
                                    pass
                elif body.key == "openai_embedding_model":
                    if chosen.embedding_dimensions:
                        set_setting(
                            session,
                            "openai_embedding_dimensions",
                            chosen.embedding_dimensions,
                            updated_by=_admin.user_id,
                        )
                    if chosen.provider == "openai":
                        set_setting(
                            session,
                            "openai_api_key",
                            api_key,
                            updated_by=_admin.user_id,
                        )

    # Never echo a secret back in the response — it'd land in access
    # logs and browser devtools. The GET path already masks; this
    # closes the same gap on the write path for every secret key,
    # existing provider api_keys included.
    display_value = mask_secret(applied) if body.key in SECRET_KEYS else applied
    return {"key": body.key, "applied": True, "value": display_value}


__all__ = ["router"]
