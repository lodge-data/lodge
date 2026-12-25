"""The write gate for one relationship and both of its endpoints.

A relationship write changes what the graph says about two entities, so it
requires the canonical ``write`` operation on the relationship (for the
selected properties) and on each endpoint entity of the relationship's own
project as a whole. An endpoint in another project of the organization is not
written, because the link belongs to this project exactly as when it was
created. It still requires ``read`` on that endpoint in its own project, so a
caller who can read the other project but not a restricted record there cannot
edit or remove a link to it. Every refusal, including an endpoint the caller
cannot read, answers exactly as a missing relationship does.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.ontology.entity_read_policy import enforce_object_operation
from backend.core.ontology.registry.common import readable_relationship_endpoint
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import ProjectionContractError
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)


def enforce_relationship_write(
    session: Session,
    relationship: Any,
    *,
    properties: Collection[str] | None = (),
    not_found_detail: str,
) -> None:
    """Require ``write`` on ``relationship`` and its own endpoints, ``read`` on foreign ones."""

    enforce_object_operation(
        session,
        relationship,
        target_kind="relationship",
        operation="write",
        properties=properties,
        not_found_detail=not_found_detail,
    )
    for endpoint_id, endpoint_project_id in _distinct_endpoints(relationship):
        try:
            if endpoint_project_id is None or endpoint_project_id == relationship.project_id:
                require_operation(
                    session, relationship.project_id, AssetKind.ENTITY, endpoint_id, "write"
                )
            else:
                _require_foreign_endpoint_read(session, relationship, endpoint_id)
        except (OperationRefused, ProjectionContractError) as exc:
            raise HTTPException(status_code=404, detail=not_found_detail) from exc


def _distinct_endpoints(relationship: Any) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
    """Each distinct endpoint with its stamped project (null: the relationship's own)."""

    return list(
        dict.fromkeys(
            (
                (relationship.from_entity_id, relationship.from_entity_project_id),
                (relationship.to_entity_id, relationship.to_entity_project_id),
            )
        )
    )


def _require_foreign_endpoint_read(
    session: Session, relationship: Any, endpoint_id: uuid.UUID
) -> None:
    """Require ``read`` on an endpoint of another project, in that project.

    The endpoint is loaded the way a new link loads it (row-level security on
    its owner's Main, same tenant, ``ontology.data.read`` on its project), so a
    record the caller cannot read refuses exactly as a missing one does.
    """

    entity = readable_relationship_endpoint(
        session, endpoint_id, relationship.project_id, "endpoint"
    )
    require_operation(session, entity.project_id, AssetKind.ENTITY, entity.id, "read")


__all__ = ["enforce_relationship_write"]
