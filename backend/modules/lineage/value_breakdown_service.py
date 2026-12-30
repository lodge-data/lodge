"""Answer a breakdown request: read each project's contributors, then group them.

Shared by the signed-in route and the published-app route; each decides which
projects the caller may read and records the disclosure in its own way.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from sqlmodel import Session

from backend.modules.assets import AssetKind
from backend.modules.lineage.access import load_project_ids
from backend.modules.lineage.value_breakdown import compute_breakdown
from backend.modules.lineage.value_breakdown_models import (
    BreakdownContributors,
    BreakdownRequest,
    BreakdownResponse,
)
from backend.modules.lineage.value_breakdown_read import (
    ReadContributors,
    read_entities,
    read_relationships,
)


@dataclass(frozen=True)
class BreakdownAnswer:
    response: BreakdownResponse
    #: Project -> how many of its records were shown, for the disclosure audit.
    shown_by_project: dict[uuid.UUID, int]


def answer_breakdown(
    session: Session,
    body: BreakdownRequest,
    *,
    home_project: uuid.UUID,
    readable: Callable[[uuid.UUID], bool],
    released_types: frozenset[str] | None = None,
) -> BreakdownAnswer:
    """``body`` broken down over what the caller may read.

    A record in a project the caller may not read is answered in
    ``home_project``, where it resolves to a tombstone or to nothing, exactly
    as the single-record read answers an id it cannot place. ``released_types``
    are the only types of linked record it may name; ``None`` is every type.
    """

    entity_ids = list(dict.fromkeys(ref.entity_id for ref in body.refs if ref.entity_id))
    relationship_ids = list(
        dict.fromkeys(ref.relationship_id for ref in body.refs if ref.relationship_id)
    )
    # Each record's read properties, in the order the app read them.
    properties: dict[uuid.UUID, dict[str, None]] = defaultdict(dict)
    for ref in body.refs:
        target = ref.entity_id or ref.relationship_id
        if target is not None:
            properties[target].update(dict.fromkeys(ref.property_names))
    read_order = {target: list(names) for target, names in properties.items()}
    owners = load_project_ids(
        session,
        [(AssetKind.ENTITY, entity_id) for entity_id in entity_ids]
        + [(AssetKind.RELATIONSHIP, relationship_id) for relationship_id in relationship_ids],
    )
    entities_by_project: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for entity_id in entity_ids:
        project = owners.get((AssetKind.ENTITY, entity_id))
        entities_by_project[
            project if project is not None and readable(project) else home_project
        ].append(entity_id)
    relationships_by_project: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    read = ReadContributors()
    for relationship_id in relationship_ids:
        project = owners.get((AssetKind.RELATIONSHIP, relationship_id))
        if project is not None and readable(project):
            relationships_by_project[project].append(relationship_id)
        else:
            read.hidden += 1
    shown: dict[uuid.UUID, int] = {}
    for project, ids in entities_by_project.items():
        if not readable(project):
            read.hidden += len(ids)
            continue
        part = read_entities(session, project, ids, read_order, released_types)
        shown[project] = len(part.contributors)
        read.extend(part)
    for project, ids in relationships_by_project.items():
        read.extend(read_relationships(session, project, ids, read_order))
    computed = compute_breakdown(read.population(), body)
    response = BreakdownResponse(
        contributors=BreakdownContributors(
            total=len(read.contributors) + read.hidden + read.deleted,
            shown=len(read.contributors),
            hidden=read.hidden,
            deleted=read.deleted,
        ),
        **computed,
    )
    return BreakdownAnswer(response=response, shown_by_project=shown)


__all__ = ["BreakdownAnswer", "answer_breakdown"]
