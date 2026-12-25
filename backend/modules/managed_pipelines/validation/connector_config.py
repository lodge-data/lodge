"""Connector-owned node config validation for managed pipelines."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import jsonschema
from cryptography.fernet import InvalidToken

from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.registry import SourceRegistryError
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.typed_io import INPUT_BINDINGS_KEY, UPSTREAM_KEY

CONNECTOR_NODE_CONFIG_KEY = "connector_config"


def node_connector_settings(
    connector_type: str, config: Mapping[str, Any] | None
) -> dict[str, Any]:
    """The part of a connection's settings that a pipeline step may carry.

    A connection's ``config_json`` also holds connection-level keys the source
    spec does not declare, such as ``resource_labels`` (display names for the
    picked folders). Copying them onto a step made every bind of an existing
    connection fail validation with "unknown keys".
    """

    if not config:
        return {}
    try:
        spec = SourceRegistry.get(connector_type).spec()
    except (SourceRegistryError, NotImplementedError):
        return {}
    allowed_keys = set((spec.config_schema.get("properties") or {}).keys())
    return {key: value for key, value in config.items() if key in allowed_keys}


def validate_connector_node_config(
    connector: ConnectorConfig,
    value: Any,
) -> dict[str, Any]:
    """Validate node-owned connector settings against the connector type."""

    if value in (None, {}):
        return {}
    if not isinstance(value, dict):
        raise ManagedPipelineValidationError(f"{CONNECTOR_NODE_CONFIG_KEY} must be an object")
    try:
        source_cls = SourceRegistry.get(connector.connector_type)
        spec = source_cls.spec()
    except (SourceRegistryError, NotImplementedError) as exc:
        raise ManagedPipelineValidationError(
            f"connector_type {connector.connector_type!r} has no editable spec"
        ) from exc
    try:
        jsonschema.validate(value, spec.config_schema)
    except jsonschema.ValidationError as exc:
        raise ManagedPipelineValidationError(f"{CONNECTOR_NODE_CONFIG_KEY}: {exc.message}") from exc
    allowed_keys = set((spec.config_schema.get("properties") or {}).keys())
    unknown = sorted(set(value) - allowed_keys)
    if unknown:
        raise ManagedPipelineValidationError(f"{CONNECTOR_NODE_CONFIG_KEY}: unknown keys {unknown}")

    merged_config = {**dict(connector.config_json or {}), **value}
    if connector.account_id is not None:
        from sqlalchemy.orm import object_session

        from backend.core.connectors.security.accounts import enforce_resource_config
        from backend.models.connectors.accounts import ConnectorAccount

        session = object_session(connector)
        account = session.get(ConnectorAccount, connector.account_id) if session else None
        if account is None:
            raise ManagedPipelineValidationError("Connection unavailable")
        enforce_resource_config(account, merged_config)
        return value
    try:
        credentials = decrypt_credentials(connector.credentials_encrypted)
    except InvalidToken as exc:
        raise ManagedPipelineValidationError(
            "connector credentials cannot be decrypted; reconnect this credential set"
        ) from exc
    # Construct the source to validate the cross-field invariants JSON Schema
    # can't, but only when credentials exist. A configure-later connector has
    # none yet, and credentialed sources (e.g. S3) raise when their keys are
    # absent -- constructing here would 500 a legitimate "save the config now,
    # add credentials from the connector setup UI later" edit. Shape was already
    # validated above; full construction resumes once credentials are present.
    # Mirrors the connector PATCH endpoint's skip-when-no-credentials guard.
    if credentials:
        try:
            source_cls(credentials=credentials, config=merged_config)
        except (ValueError, RuntimeError) as exc:
            # Source config/credential errors subclass ValueError (CoinGecko,
            # Postgres, ...) or RuntimeError (S3ConfigError). Both are operator-
            # actionable 400s; constructors must not perform I/O, so anything
            # raised here is a config problem, never a transient failure.
            raise ManagedPipelineValidationError(str(exc)) from exc
    return value


def validate_connector_input_bindings(config: Mapping[str, Any]) -> None:
    raw = config.get(INPUT_BINDINGS_KEY)
    if raw is None:
        return
    if not isinstance(raw, list):
        raise ManagedPipelineValidationError("input_bindings must be a list")

    seen_config_fields: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ManagedPipelineValidationError("input_bindings entries must be objects")
        upstream = item.get(UPSTREAM_KEY)
        if upstream is not None and (not isinstance(upstream, str) or not upstream.strip()):
            raise ManagedPipelineValidationError(
                f"input_bindings[{index}].upstream_node_key must be a non-empty string"
            )
        config_field = item.get("config_field")
        if upstream is not None and (not isinstance(config_field, str) or not config_field.strip()):
            raise ManagedPipelineValidationError(
                f"input_bindings[{index}].config_field must be a non-empty string"
            )
        if isinstance(config_field, str) and config_field.strip():
            normalized = config_field.strip()
            if normalized in seen_config_fields:
                raise ManagedPipelineValidationError(
                    f"connector input_bindings duplicate config_field {normalized!r}"
                )
            seen_config_fields.add(normalized)


def _validate_stream_analytics_config(config: Mapping[str, Any]) -> None:
    for key in ("entity_column", "time_column", "value_column"):
        value = config.get(key)
        if value is not None and not isinstance(value, str):
            raise ManagedPipelineValidationError(f"{key} must be a string")
    for key, minimum, maximum in (
        ("window_size", 2, 10000),
        ("window_seconds", 1, 86400),
        ("progress_every_rows", 100, 1000000),
        ("risk_feed_limit", 1, 1000),
        ("divergence_feed_limit", 1, 1000),
        ("stale_after_seconds", 1, 86400),
        ("quiet_period_seconds", 1, 86400),
    ):
        value = config.get(key)
        if value is None:
            continue
        if not isinstance(value, int) or isinstance(value, bool):
            raise ManagedPipelineValidationError(f"{key} must be an integer")
        if value < minimum or value > maximum:
            raise ManagedPipelineValidationError(f"{key} must be between {minimum} and {maximum}")
    for key in ("zscore_threshold", "drift_threshold"):
        value = config.get(key)
        if value is None:
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise ManagedPipelineValidationError(f"{key} must be a non-negative number")
    for key in ("include_risk_feed", "include_divergence_feed", "include_surveillance_feed"):
        value = config.get(key)
        if value is not None and not isinstance(value, bool):
            raise ManagedPipelineValidationError(f"{key} must be a boolean")
    for key in ("divergence_reference_entities", "expected_entities", "duplicate_key_columns"):
        values = config.get(key)
        if values is None:
            continue
        if not isinstance(values, list):
            raise ManagedPipelineValidationError(f"{key} must be a list")
        if any(not isinstance(item, str) or not item.strip() for item in values):
            raise ManagedPipelineValidationError(f"{key} entries must be non-empty strings")


def validate_row_filter(raw: Any) -> None:
    if raw is None:
        return
    if not isinstance(raw, Mapping):
        raise ManagedPipelineValidationError("row_filter must be an object")
    field = raw.get("field")
    if not isinstance(field, str) or not field.strip():
        raise ManagedPipelineValidationError("row_filter.field must be a non-empty string")
    operators = [key for key in ("equals", "not_equals", "exists") if key in raw]
    if len(operators) != 1:
        raise ManagedPipelineValidationError(
            "row_filter must specify exactly one of equals, not_equals, or exists"
        )
    if "exists" in raw and not isinstance(raw.get("exists"), bool):
        raise ManagedPipelineValidationError("row_filter.exists must be a boolean")


__all__ = [
    "CONNECTOR_NODE_CONFIG_KEY",
    "node_connector_settings",
    "_validate_stream_analytics_config",
    "validate_connector_input_bindings",
    "validate_connector_node_config",
    "validate_row_filter",
]
