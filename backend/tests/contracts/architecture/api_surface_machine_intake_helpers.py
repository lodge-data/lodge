"""Machine intake proof helpers for the API surface contract."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_INGEST = "backend/api/machine_intake/ingest.py"
_SOURCES = "backend/api/machine_intake/sources.py"


def machine_intake_boundary_helper_specs(factory: Callable[..., Any]) -> tuple[Any, ...]:
    return (
        factory(
            requirement="auth_protocol",
            name="_ingest",
            module=_INGEST,
            required_calls=frozenset({"_authorize"}),
            rationale="Batch ingest authenticates the per-source bearer token before parsing.",
        ),
        factory(
            requirement="auth_protocol",
            name="_authorize",
            module=_INGEST,
            required_calls=frozenset({"authenticate_token"}),
            rationale="The bearer token is matched by SHA-256 hash to exactly one intake source.",
        ),
        factory(
            requirement="project_policy",
            name="_ingest",
            module=_INGEST,
            required_calls=frozenset({"_authorize"}),
            rationale="Ingest applies workspace-sync policy before any message is stored.",
        ),
        factory(
            requirement="project_policy",
            name="_authorize",
            module=_INGEST,
            required_calls=frozenset({"ensure_ingestion_allowed"}),
            rationale="A disconnected connector or a policy-blocked project refuses ingestion.",
        ),
        factory(
            requirement="tenant_context",
            name="_ingest",
            module=_INGEST,
            required_calls=frozenset({"_authorize"}),
            rationale="Tenant and project come from the authenticated endpoint, never the request.",
        ),
        factory(
            requirement="tenant_context",
            name="_authorize",
            module=_INGEST,
            required_calls=frozenset({"service_endpoint_scope"}),
            rationale="Policy checks run in the source's own organization, as its project owner.",
        ),
        factory(
            requirement="project_access",
            name="_readable",
            module=_SOURCES,
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Endpoint reads resolve a connector only after connector.read on its "
            "project.",
        ),
        factory(
            requirement="project_role",
            name="_readable",
            module=_SOURCES,
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Endpoint reads require the connector.read capability.",
        ),
        factory(
            requirement="project_policy",
            name="_readable",
            module=_SOURCES,
            required_calls=frozenset({"verify_project_export_controls"}),
            rationale="Endpoint reads apply ASSET_READ_METADATA export controls.",
        ),
        factory(
            requirement="project_access",
            name="_writable",
            module=_SOURCES,
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Token issue resolves a connector only after asset.write.content on "
            "its project.",
        ),
        factory(
            requirement="project_role",
            name="_writable",
            module=_SOURCES,
            required_calls=frozenset({"verify_project_capability"}),
            rationale="Token issue requires the asset.write.content capability.",
        ),
        factory(
            requirement="project_policy",
            name="_writable",
            module=_SOURCES,
            required_calls=frozenset({"verify_project_export_controls"}),
            rationale="Token issue applies ASSET_WRITE_CONTENT export controls.",
        ),
    )
