"""Connector creation controls for Automation Builder agent tools."""

from __future__ import annotations

import uuid
from typing import Any

import jsonschema
from cryptography.fernet import InvalidToken

from backend.core.agent.workflow_automation.connector_types import (
    canonical_connector_type,
)
from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.core.connectors.service_state import connection_in_service
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.registry import SourceRegistryError
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project


def create_workflow_connector(
    session,
    *,
    project: Project,
    connector_type: str,
    display_name: str,
    config: dict[str, Any],
    credentials: dict[str, Any],
    reuse_credentials_from_connector_id: uuid.UUID | None,
    user=None,
) -> ConnectorConfig:
    """Create a validated first-party connector config for generated workflows."""

    connector_type = canonical_connector_type(connector_type)
    try:
        source_cls = SourceRegistry.get(connector_type)
    except SourceRegistryError as exc:
        raise ValueError(f"Unknown connector_type: {connector_type}") from exc

    spec = source_cls.spec()
    if spec.supports_oauth and reuse_credentials_from_connector_id is None:
        raise ValueError(
            f"Connector type {connector_type!r} requires the OAuth flow; authorize it "
            "from the connector admin UI before using it in a pipeline."
        )

    account = None
    resolved_credentials = credentials
    if reuse_credentials_from_connector_id is not None:
        if user is None:
            raise ValueError("An authenticated user is required to reuse a saved key.")
        from backend.core.connectors.security.key_reuse import reuse_saved_key

        resolved_credentials, account = reuse_saved_key(
            session,
            project=project,
            source_id=reuse_credentials_from_connector_id,
            connector_type=connector_type,
            user=user,
            config=config,
        )

    # A connector whose required config or credentials the operator has not yet
    # supplied is persisted as a ``configuration_required`` placeholder so the
    # agent can wire a connector node now and the operator can finish setup from
    # the connector setup UI. This works for any connector type (S3, databases,
    # API-key sources, ...), not a hardcoded few. A fully-supplied connector is
    # strictly validated and persisted ``active``.
    resolved_credentials = {
        key: value for key, value in resolved_credentials.items() if not key.startswith("__lodge_")
    }
    missing_config = _missing_required_fields(spec.config_schema, config)
    requires_credentials = _spec_requires_credentials(spec, config)
    is_complete = not missing_config and (bool(resolved_credentials) or not requires_credentials)

    if is_complete:
        _validate_for_type(
            connector_type,
            config,
            spec.config_schema,
            field_name="config",
            partial=False,
        )
        _validate_for_type(
            connector_type,
            resolved_credentials,
            spec.credentials_schema,
            field_name="credentials",
            partial=False,
        )
        try:
            source_cls(credentials=resolved_credentials, config=config)
        except Exception as exc:  # noqa: BLE001 - connector constructors validate user config.
            raise ValueError(
                f"Connector type {connector_type!r} rejected the supplied config: {exc}"
            ) from exc
        status = "active"
    else:
        # Configure-later draft: still reject malformed input (unknown keys, wrong
        # types of whatever IS provided) but allow the required fields to be filled
        # in later. The placeholder cannot sync until it reaches ``active``.
        _validate_for_type(
            connector_type,
            config,
            spec.config_schema,
            field_name="config",
            partial=True,
        )
        _validate_for_type(
            connector_type,
            resolved_credentials,
            spec.credentials_schema,
            field_name="credentials",
            partial=True,
        )
        status = "configuration_required"

    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type=connector_type,
        display_name=display_name,
        credentials_encrypted=encrypt_credentials(resolved_credentials),
        config_json=config,
        status=status,
    )
    if account is not None:
        from backend.core.connectors.security.grants import bind_account

        bind_account(connector, account)
    elif resolved_credentials or requires_credentials:
        if user is None:
            raise ValueError("An authenticated owner is required to connect an account.")
        from backend.core.connectors.security.grants import (
            ConnectionAccess,
            bind_account,
            create_account,
        )

        account = create_account(
            session,
            project=project,
            user=user,
            connector_type=connector_type,
            display_name=display_name,
            credentials=resolved_credentials,
            config=config,
            access=ConnectionAccess(),
        )
        if status == "configuration_required":
            account.status = "configuring"
            session.add(account)
        bind_account(connector, account)
    session.add(connector)
    session.commit()
    session.refresh(connector)
    return connector


def schema_shape_hint(schema: dict[str, Any]) -> str:
    """One-line description of what a connector schema actually accepts.

    Appended to every rejection so the caller can correct the payload from
    the error alone. A rejection that only says a key was wrong reads like
    the connector type is unavailable, which is how an agent ends up
    reporting a platform blocker instead of retrying with the right fields.
    """
    properties = schema.get("properties") or {}
    if not properties:
        return "this connector accepts no fields here"
    required = _required_fields(schema)
    optional = sorted(key for key in properties if key not in set(required))
    parts = []
    if required:
        parts.append("required: " + ", ".join(required))
    if optional:
        parts.append("optional: " + ", ".join(optional))
    return "; ".join(parts)


def _validate_for_type(
    connector_type: str,
    payload: dict[str, Any],
    schema: dict[str, Any],
    *,
    field_name: str,
    partial: bool,
) -> None:
    """Validate against a type's schema, naming the type in any failure.

    Without the type name a schema rejection is indistinguishable from
    "this connector type does not exist", so a caller that guessed the
    field names concludes the platform lacks the connector.
    """
    validator = (
        _validate_partial_payload_against_schema if partial else _validate_payload_against_schema
    )
    try:
        validator(payload, schema, field_name=field_name)
    except ValueError as exc:
        raise ValueError(
            f"connector_type {connector_type!r} is registered, but the supplied {exc}"
        ) from exc


def _validate_payload_against_schema(
    payload: dict[str, Any],
    schema: dict[str, Any],
    *,
    field_name: str,
) -> None:
    hint = schema_shape_hint(schema)
    try:
        jsonschema.validate(payload, schema)
    except jsonschema.ValidationError as exc:
        raise ValueError(f"{field_name}: {exc.message} ({field_name} accepts {hint})") from exc
    allowed_keys = set((schema.get("properties") or {}).keys())
    unknown = sorted(set(payload) - allowed_keys)
    if unknown:
        raise ValueError(f"{field_name}: unknown keys {unknown} ({field_name} accepts {hint})")


def _validate_partial_payload_against_schema(
    payload: dict[str, Any],
    schema: dict[str, Any],
    *,
    field_name: str,
) -> None:
    """Validate a configure-later draft: shape only, missing required allowed.

    Drops the top-level ``required`` constraint so an operator can fill the
    fields in later, while still rejecting unknown keys and type-mismatched
    values for whatever the agent did supply.
    """
    partial_schema = {key: value for key, value in schema.items() if key != "required"}
    _validate_payload_against_schema(payload, partial_schema, field_name=field_name)


def _required_fields(schema: dict[str, Any]) -> list[str]:
    if schema.get("type") != "object":
        return []
    return [item for item in (schema.get("required") or []) if isinstance(item, str) and item]


def _missing_required_fields(
    schema: dict[str, Any],
    config: dict[str, Any] | None,
) -> list[str]:
    """Required config property names absent or blank in ``config``."""
    present = config or {}
    return [
        field for field in _required_fields(schema) if not str(present.get(field) or "").strip()
    ]


def _spec_requires_credentials(
    spec: Any,
    config: dict[str, Any] | None = None,
) -> bool:
    if bool(getattr(spec, "supports_oauth", False)):
        return True
    credentials_schema = getattr(spec, "credentials_schema", None) or {}
    if credentials_schema.get("required"):
        return True
    auth_type = str((config or {}).get("auth_type") or "").strip().lower()
    return bool(auth_type and auth_type != "none" and (credentials_schema.get("properties") or {}))


def connector_has_credentials(connector: ConnectorConfig) -> bool:
    """True if the connector has decryptable, non-empty credentials.

    Lets the agent decide whether to reuse an existing connector's credentials
    (``reuse_credentials_from_connector_id``) or ask the operator for fresh ones.
    Never exposes the credential values themselves.
    """
    if connector.account_id is not None:
        return connection_in_service(connector.status, connector.last_error_kind)
    if not connector.credentials_encrypted:
        return False
    try:
        credentials = decrypt_credentials(connector.credentials_encrypted)
    except (InvalidToken, ValueError):
        return False
    return bool(credentials)


def serialize_workflow_connector(connector: ConnectorConfig) -> dict[str, Any]:
    from backend.core.agent.workflow_automation.connector_capabilities import (
        workflow_connector_execution_capabilities,
    )

    features: dict[str, Any] = {}
    output_kinds: list[str] = []
    missing_required_config: list[str] = []
    requires_credentials = False
    try:
        source_cls = SourceRegistry.get(connector.connector_type)
        spec = source_cls.spec()
        features = spec.features
        output_kinds = list(source_cls.OUTPUT_KINDS)
        missing_required_config = _missing_required_fields(
            spec.config_schema, connector.config_json or {}
        )
        requires_credentials = _spec_requires_credentials(
            spec,
            connector.config_json or {},
        )
    except SourceRegistryError:
        features = {}
        output_kinds = []
    has_credentials = connector_has_credentials(connector)
    result = {
        "id": str(connector.id),
        "connector_type": connector.connector_type,
        "display_name": connector.display_name or connector.connector_type,
        "status": connector.status,
        "config": connector.config_json or {},
        "features": features,
        "output_kinds": output_kinds,
        "has_credentials": has_credentials,
        # What the operator must still supply before the connector can sync. Empty
        # for a fully-configured connector; populated for a configure-later draft.
        "missing_required_config": missing_required_config,
        "requires_credentials": requires_credentials,
    }
    capabilities = workflow_connector_execution_capabilities(
        connector,
        has_credentials=has_credentials,
    )
    if capabilities:
        result["execution_capabilities"] = capabilities
    return result
