"""The one filter every serialized profile goes through.

A profile snapshot copies property values and carries a generated summary and
claim groups that quote them. Row-level security withholds the whole profile of
a record whose protected value the caller is not cleared for, so a readable
profile never quotes a value the caller cannot read. A non-read operation (an
agent context) or a public read additionally drops the properties that
operation may not use; pass the result to ``entity_profile_to_public_dict`` so
the summary and claim groups follow it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation


def visible_profile_properties(
    session: Session,
    *,
    entity: Entity,
    profile_properties: Mapping[str, Any] | None,
    operation: AccessOperation = "read",
    refused: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Profile properties the caller may disclose for ``operation``.

    A record refused for the operation as a whole discloses no property.
    ``refused`` is this record's ``operation_denials`` entry for ``operation``
    when a list read them for the whole page in one batch; without it the
    record's refusals are read here.
    """

    candidate = dict(profile_properties or {})
    if not required_operations(operation):
        return candidate
    if refused is None:
        refused = operation_denials(
            session, entity.project_id, AssetKind.ENTITY, [entity.id], operation
        ).get(entity.id, frozenset())
    if "" in refused:
        return {}
    return {name: value for name, value in candidate.items() if name not in refused}


__all__ = ["visible_profile_properties"]
