"""Connector summaries exposed to the automation builder agent tools."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import select

from backend.core.agent.workflow_automation.connector_controls import (
    serialize_workflow_connector,
)
from backend.core.agent.workflow_automation.connector_types import (
    canonical_connector_type,
    connector_type_aliases,
)
from backend.core.connectors.service_state import in_service_clause
from backend.core.connectors.sources import SourceRegistry
from backend.models.connectors.configs import ConnectorConfig


def load_available_connectors(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> list[dict[str, Any]]:
    connectors = list(
        session.exec(
            select(ConnectorConfig)
            .where(ConnectorConfig.project_id == project_id)
            .where(ConnectorConfig.tenant_id == tenant_id)
            .where(in_service_clause())
            .order_by(ConnectorConfig.display_name)
        ).all()
    )
    return [serialize_workflow_connector(connector) for connector in connectors]


def _schema_field_names(schema: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (required, optional) property names for a connector schema."""
    properties = schema.get("properties") or {}
    required = [
        name
        for name in (schema.get("required") or [])
        if isinstance(name, str) and name in properties
    ]
    optional = sorted(name for name in properties if name not in set(required))
    return required, optional


def _name_adds_nothing(connector_type: str, display_name: str) -> bool:
    """Whether the type id already names the product, as ``jira`` does ``Jira Cloud``."""

    def letters(text: str) -> str:
        return "".join(char for char in text.casefold() if char.isalnum())

    return letters(connector_type) in letters(display_name)


def load_available_connector_types(
    detail_for: str | None = None,
) -> list[dict[str, Any]]:
    """Catalog of registered connector types, compact enough to survive history.

    The agent's history keeps about 8K characters of a tool result and cuts the
    rest. A type that falls past the cut is invisible to the agent, which then
    reports a registered connector as missing. So every type gets an entry with
    what is needed to CHOOSE it, and nothing that is a default:

    - ``display_name`` only when the type id does not already name the product.
    - ``output_kinds`` only when it is not just tables.
    - ``supports_oauth``: a person signs in from the connector setup UI, so the
      agent cannot create this type. No field names.
    - ``needs_credentials``: the type requires a secret from a person. No field
      names; ``detail_for`` returns them.
    - Any other type can be created from the request alone, so its entry names
      its required config and its optional credentials.

    ``detail_for`` (a connector type or alias) adds the full config and
    credentials schemas, features and documentation link for exactly that type.
    """
    wanted_detail = canonical_connector_type(detail_for) if detail_for else None
    connector_types: list[dict[str, Any]] = []
    for connector_type in SourceRegistry.list_types():
        source_cls = SourceRegistry.get(connector_type)
        spec = source_cls.spec()
        detailed = connector_type == wanted_detail
        config_required, config_optional = _schema_field_names(spec.config_schema)
        credential_required, credential_optional = _schema_field_names(spec.credentials_schema)
        features = spec.features or {}
        output_kinds = list(source_cls.OUTPUT_KINDS)

        entry: dict[str, Any] = {"connector_type": connector_type}
        if detailed or not _name_adds_nothing(connector_type, spec.display_name):
            entry["display_name"] = spec.display_name
        if detailed or output_kinds != ["tables"]:
            entry["output_kinds"] = output_kinds
        aliases = connector_type_aliases(connector_type)
        if aliases:
            entry["accepted_aliases"] = aliases
        # The builder contract tells the agent to prefer a stream-capable type
        # for live, tick and monitor requests, so the flag stays in the entry.
        if features.get("supports_streaming") or features.get("supports_live_capture"):
            entry["streaming"] = True
        if spec.supports_oauth:
            entry["supports_oauth"] = True
        elif credential_required:
            entry["needs_credentials"] = True
        if detailed or not (spec.supports_oauth or credential_required):
            if config_required:
                entry["config_required"] = config_required
            if credential_required or credential_optional:
                entry["credential_fields"] = credential_required + credential_optional
        if detailed:
            entry["documentation_url"] = spec.documentation_url
            entry["config_schema"] = spec.config_schema
            entry["credentials_schema"] = spec.credentials_schema
            entry["features"] = spec.features
            entry["config_optional"] = config_optional
        connector_types.append(entry)
    return connector_types
