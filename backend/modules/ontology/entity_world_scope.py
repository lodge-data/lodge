"""World-view filtering shared by ontology entity read paths."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.identity_resolution.type_scope import (
    world_view_excluded_entity_types,
)


def world_only_predicate_sql(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    world_only: bool,
    params: dict[str, Any],
    requested_types: Collection[str] = (),
) -> str:
    """Bind and exclude operational entity types from a world-view read.

    The world view keeps operational rows out of an unfiltered read. A type
    the caller names is an explicit request for its rows, whatever its
    stratum, so listings and counts of a named type agree.
    """

    if not world_only or requested_types:
        # When the caller names explicit entity_type(s), the query already
        # constrains ``entity_row.entity_type`` to those types, and named types
        # are never excluded by world_only. Skipping avoids loading all type
        # definitions on every typed listing/page read.
        return ""
    non_world = set(
        world_view_excluded_entity_types(session, tenant_id=tenant_id, project_id=project_id)
    )
    if not non_world:
        return ""
    params["excluded_entity_types"] = sorted(non_world)
    return "AND NOT (entity_row.entity_type = ANY(CAST(:excluded_entity_types AS text[])))\n"


__all__ = ["world_only_predicate_sql"]
