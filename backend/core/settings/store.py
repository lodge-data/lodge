"""Persistent settings overrides backed by the system_settings DB table."""

import logging
import threading
import time
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, select

from backend.config import settings
from backend.models.tenants.system_settings import SystemSetting

logger = logging.getLogger(__name__)


# Curated whitelist of keys that admins can edit at runtime via the
# system_settings table. Keys not in this set are read-only.
MUTABLE_KEYS: dict[str, type] = {
    "deployment_resource_limits": dict,
    "default_max_storage_gb": int,
    "default_tenant_resource_limits": dict,
    "default_tenant_ai_funding": dict,
    "metering_enabled": bool,
    "agent_model": str,
    "agent_max_output_tokens": int,
    "openai_api_key": str,
    "openai_embedding_model": str,
    "openai_embedding_dimensions": int,
    "chunk_size_tokens": int,
    "chunk_overlap_tokens": int,
    "max_tokens_per_chunk": int,
    "embedding_batch_size": int,
    "auto_extract_entities": bool,
    # Deployment default per-tenant monthly LLM cost cap (USD). A tenant's
    # own max_monthly_cost_usd (settings_json) overrides this default.
    "max_monthly_cost_usd_per_tenant": float,
    # Entity-extraction throughput knobs (foundry batch orchestrator +
    # per-document re-chunk window). Batches snapshot these at create time.
    "extraction_chunk_size_tokens": int,
    "extraction_default_concurrency": int,
    "extraction_rate_limit_stop": int,
    # Per-provider LLM credentials. The model registry filters dropdowns
    # by which provider keys are non-empty.
    "provider_openai_api_key": str,
    "provider_openai_api_base": str,
    "provider_anthropic_api_key": str,
    "provider_anthropic_api_base": str,
    "provider_google_ai_studio_api_key": str,
    "provider_google_ai_studio_api_base": str,
    "provider_xai_api_key": str,
    "provider_xai_api_base": str,
    "provider_mistral_api_key": str,
    "provider_mistral_api_base": str,
    "provider_deepseek_api_key": str,
    "provider_deepseek_api_base": str,
    "provider_minimax_api_key": str,
    "provider_minimax_api_base": str,
    "provider_openrouter_api_key": str,
    "provider_openrouter_api_base": str,
    "provider_azure_openai_api_key": str,
    "provider_azure_openai_api_base": str,
    "provider_custom_api_key": str,
    "provider_custom_api_base": str,
    # Managed transform providers. These credentials are server-level
    # settings, not per-transform operation_config values.
    "web_search_default_provider": str,
    "searxng_base_url": str,
    "exa_api_key": str,
    "exa_search_api_url": str,
    # OpenSearch. The cached client in the worker that processed the
    # PATCH is reset so the change shows up immediately on that worker,
    # but uvicorn runs multiple workers — operators should restart the
    # api container for a consistent state across all workers.
    "opensearch_enabled": bool,
    "opensearch_url": str,
    "opensearch_user": str,
    "opensearch_password": str,
    "opensearch_verify_certs": bool,
    # Authentication. Values are persisted as system settings so the
    # admin Authentication page can be the operator source of truth.
    "oidc_enabled": bool,
    "oidc_provider_url": str,
    "oidc_client_id": str,
    "oidc_client_secret": str,
    "oidc_redirect_uri": str,
    "oidc_scopes": str,
    "oidc_auto_create_users": bool,
    "oidc_allowed_email_domains": list,
    "oidc_allowed_google_hd": list,
    "oidc_allowed_groups": list,
    "oidc_admin_groups": list,
    "oidc_groups_claim": str,
    "oidc_require_invitation": bool,
    "oidc_require_mfa": bool,
    "oidc_required_amr_values": list,
    "auth_idle_timeout_minutes": int,
    "scim_auth_token": str,
    "saml_enabled": bool,
    "saml_sp_entity_id": str,
    "saml_sp_base_url": str,
    "saml_idp_entity_id": str,
    "saml_idp_sso_url": str,
    "saml_idp_certificate": str,
    "saml_sp_certificate": str,
    "saml_sp_private_key": str,
    "saml_auto_create_users": bool,
    "saml_allowed_email_domains": list,
    "saml_attr_email": str,
    "saml_attr_display_name": str,
    # Email / SMTP — powers notification digests.
    # smtp_host="" disables all outbound email silently.
    "smtp_host": str,
    "smtp_port": int,
    "smtp_user": str,
    "smtp_password": str,
    "smtp_from": str,
    "smtp_starttls": bool,
    # Object storage. Changing backend requires restarting
    # the api + worker containers. S3 keys are secrets.
    "object_storage_backend": str,
    "object_storage_local_root": str,
    "object_storage_s3_bucket": str,
    "object_storage_s3_region": str,
    "object_storage_s3_endpoint_url": str,
    "object_storage_s3_access_key_id": str,
    "object_storage_s3_secret_access_key": str,
    "object_storage_encryption_key": str,
    # Snapshot backup storage. Separate from object storage because
    # database dumps are global operational artifacts, not tenant assets.
    "backup_store": str,
    "backup_dir": str,
    "backup_s3_bucket": str,
    "backup_s3_prefix": str,
    "backup_s3_region": str,
    "backup_s3_endpoint_url": str,
    "backup_s3_access_key_id": str,
    "backup_s3_secret_access_key": str,
    "backup_s3_server_side_encryption": str,
    "backup_s3_kms_key_id": str,
    "backup_azure_account_url": str,
    "backup_azure_container": str,
    "backup_pg_dump_bin": str,
    "backup_pg_restore_bin": str,
    # Observability. otel_enabled + otel_endpoint are the
    # two high-value runtime toggles; the rest are advanced tuning.
    "otel_enabled": bool,
    "otel_endpoint": str,
    "otel_service_name": str,
    "otel_sample_ratio": float,
    "otel_capture_sql_statement": bool,
    "otel_resource_attributes": str,
    "otel_trace_viewer_url": str,
    "sentry_dsn": str,
    "sentry_environment": str,
    "sentry_traces_sample_rate": float,
    # Scheduled task master switch + per-task enable flags.
    # Cron expressions are env-only (need restart for consistent cadence
    # across workers). Toggling enabled is safe at runtime.
    "scheduled_tasks_enabled": bool,
    "scheduled_backup_enabled": bool,
    "scheduled_retention_policies_enabled": bool,
    "scheduled_health_compute_enabled": bool,
    "scheduled_quality_eval_enabled": bool,
    "scheduled_notifications_dispatch_enabled": bool,
    "scheduled_operational_rules_enabled": bool,
    "scheduled_operational_rules_cron": str,
    "scheduled_reply_correlation_enabled": bool,
    "scheduled_reply_correlation_cron": str,
    "scheduled_email_digest_enabled": bool,
    "scheduled_slack_dispatch_enabled": bool,
    "scheduled_self_serve_followups_enabled": bool,
    "scheduled_webhook_dispatch_enabled": bool,
    "scheduled_saved_search_alerts_enabled": bool,
    "scheduled_search_index_enabled": bool,
    "scheduled_workspace_index_enabled": bool,
    "scheduled_transform_dispatch_enabled": bool,
    "scheduled_storage_metering_enabled": bool,
    "scheduled_active_users_metering_enabled": bool,
    "scheduled_ontology_history_purge_enabled": bool,
    # Ontology history retention windows in days; 0 disables that
    # table's purge in the ontology_history_purge_daily task.
    "ontology_projection_run_retention_days": int,
    "domain_event_retention_days": int,
    "ontology_raw_observation_retention_days": int,
    "asset_graph_execution_retention_days": int,
    "ontology_extraction_batch_retention_days": int,
}

SECRET_KEYS = {
    "openai_api_key",
    "provider_openai_api_key",
    "provider_anthropic_api_key",
    "provider_google_ai_studio_api_key",
    "provider_xai_api_key",
    "provider_mistral_api_key",
    "provider_deepseek_api_key",
    "provider_minimax_api_key",
    "provider_openrouter_api_key",
    "provider_azure_openai_api_key",
    "provider_custom_api_key",
    "exa_api_key",
    "opensearch_password",
    "smtp_password",
    "object_storage_s3_secret_access_key",
    "object_storage_encryption_key",
    "backup_s3_secret_access_key",
    "oidc_client_secret",
    "scim_auth_token",
    "saml_sp_private_key",
    "sentry_dsn",
}

# Changing any of these requires dropping the cached OpenSearch client
# so the next get_search_client() call rebuilds against fresh config.
OPENSEARCH_CLIENT_KEYS = {
    "opensearch_enabled",
    "opensearch_url",
    "opensearch_user",
    "opensearch_password",
    "opensearch_verify_certs",
}


# Settings that hold a metering ResourcePolicy.
RESOURCE_POLICY_KEYS = frozenset({"deployment_resource_limits", "default_tenant_resource_limits"})


def coerce_setting(key: str, value: Any) -> Any:
    expected = MUTABLE_KEYS.get(key)
    if expected is None:
        return value
    if value is None:
        return None
    if expected is dict:
        from backend.modules.metering.policy import AIFundingPolicy, ResourcePolicy

        model = AIFundingPolicy if key == "default_tenant_ai_funding" else ResourcePolicy
        return model.model_validate(value).model_dump(mode="json")
    if expected is bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in ("1", "true", "yes", "on")
        return bool(value)
    if expected is int:
        parsed = int(value)
        if key == "default_max_storage_gb" and parsed < 0:
            raise ValueError("Storage capacity must be nonnegative")
        return parsed
    if expected is float:
        return float(value)
    if expected is list:
        if isinstance(value, list):
            items = value
        elif isinstance(value, str):
            normalized = value.replace("\n", ",")
            items = normalized.split(",")
        else:
            raise TypeError(f"Setting '{key}' must be a list")
        return [str(item).strip() for item in items if str(item).strip()]
    return str(value)


def load_overrides(session: Session) -> int:
    rows = session.exec(select(SystemSetting)).all()
    applied = 0
    for row in rows:
        if row.key not in MUTABLE_KEYS:
            continue
        try:
            value = coerce_setting(row.key, row.value)
            setattr(settings, row.key, value)
            applied += 1
        except Exception:
            logger.exception("Failed to apply setting %s", row.key)
    if applied > 0:
        logger.info("Applied %d setting override(s) from DB", applied)
    return applied


# --- cross-process propagation ------------------------------------------
#
# ``set_setting`` updates the ``settings`` singleton in the process that served
# the write, and ``load_overrides`` runs once at boot. With more than one
# uvicorn worker -- and with the background workers, which are separate
# processes entirely -- that meant an admin's change applied to exactly one
# process and stayed invisible to the rest until a restart. Picking a new agent
# model appeared to do nothing: the run landed in a worker still holding the
# value it booted with, and used a provider the operator had switched away
# from.
#
# So reads re-check the table. Not on every read: the check is a single
# ``max(updated_at)`` probe, rate-limited to one per interval per process, and
# the rows are only reloaded when that stamp actually moves. A change is
# therefore visible everywhere within the interval without a restart, and a
# quiet system pays one trivial query every few seconds.
_OVERRIDE_RECHECK_SECONDS = 2.0

_recheck_lock = threading.Lock()
_recheck_state: dict[str, Any] = {"checked_at": 0.0, "stamp": None, "loaded": False}


def note_overrides_loaded(session: Session) -> None:
    """Record the table's current stamp as already applied in this process."""
    with _recheck_lock:
        _recheck_state["stamp"] = _current_stamp(session)
        _recheck_state["checked_at"] = time.monotonic()
        _recheck_state["loaded"] = True


def _current_stamp(session: Session) -> Any:
    return session.exec(select(func.max(SystemSetting.updated_at))).one()


def refresh_overrides_if_stale(session: Session) -> None:
    """Reload DB overrides if another process has written since the last check.

    Deliberately swallows failures: a settings read is on the path of ordinary
    request handling, and a transient database problem here should degrade to
    the value already in memory rather than fail the caller.

    Each read runs in a savepoint. Swallowing a failed statement on the
    caller's own session otherwise leaves its transaction aborted, and the
    caller's next statement fails with ``InFailedSqlTransaction`` instead: a
    metering admission that probed here failed its object-storage put before
    the provider was ever called. A savepoint rolls back only the probe, so
    the caller's transaction and pending work survive either way.
    """
    now = time.monotonic()
    if now - float(_recheck_state["checked_at"]) < _OVERRIDE_RECHECK_SECONDS:
        return
    with _recheck_lock:
        # Re-check under the lock: concurrent readers that queued behind a
        # refresh must not each run another one.
        if now - float(_recheck_state["checked_at"]) < _OVERRIDE_RECHECK_SECONDS:
            return
        _recheck_state["checked_at"] = now
        try:
            with session.begin_nested():
                stamp = _current_stamp(session)
        except Exception:
            logger.warning("Settings recheck failed; keeping in-memory values", exc_info=True)
            return
        if _recheck_state["loaded"] and stamp == _recheck_state["stamp"]:
            return
        try:
            with session.begin_nested():
                load_overrides(session)
        except Exception:
            logger.exception("Failed to reload settings overrides")
            return
        _recheck_state["stamp"] = stamp
        _recheck_state["loaded"] = True


def get_current_values() -> dict[str, Any]:
    """Return the current in-memory value of every mutable setting."""
    return {key: getattr(settings, key, None) for key in MUTABLE_KEYS}


def get_overrides(session: Session) -> dict[str, Any]:
    rows = session.exec(select(SystemSetting)).all()
    return {row.key: row.value for row in rows if row.key in MUTABLE_KEYS}


def set_setting(
    session: Session,
    key: str,
    value: Any,
    updated_by: str | None = None,
) -> Any:
    if key not in MUTABLE_KEYS:
        raise ValueError(f"Setting '{key}' is not editable")

    coerced = coerce_setting(key, value)
    if key in RESOURCE_POLICY_KEYS:
        from backend.modules.metering.policy import (
            ResourcePolicy,
            refuse_unenforceable_realtime_limits,
        )

        current = getattr(settings, key, None)
        refuse_unenforceable_realtime_limits(
            ResourcePolicy.model_validate(current) if current else None,
            ResourcePolicy.model_validate(coerced) if coerced else None,
        )

    row = session.get(SystemSetting, key)
    if row is None:
        row = SystemSetting(key=key, value=coerced, updated_by=updated_by)
        session.add(row)
    else:
        from datetime import datetime, timezone

        row.value = coerced
        row.updated_by = updated_by
        row.updated_at = datetime.now(timezone.utc)
        session.add(row)
    session.commit()

    setattr(settings, key, coerced)
    # This process is now current by construction; record the new stamp so the
    # next recheck does not reload rows it already has. Other processes see the
    # moved stamp on their own recheck, which is what makes the change global.
    try:
        note_overrides_loaded(session)
    except Exception:
        logger.debug("Could not stamp settings cache after write")
    logger.info("Setting '%s' updated by %s", key, updated_by or "?")
    return coerced


def mask_secret(value: Any) -> str:
    """Mask a secret value for display, keeping the last 4 chars."""
    if not value or not isinstance(value, str):
        return ""
    if len(value) <= 8:
        return "***"
    return f"***{value[-4:]}"
