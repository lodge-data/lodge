"""By-id reads for ``query_ontology``: ids resolve through the identity resolver.

An entity id Lodge issued keeps answering after a merge or a delete. A merged-away
id answers with its survivor, a deleted id with its tombstone, and an id the agent
may not read, or that never existed, with ``not_found``. This is the same
answer ``GET /ontology/entities/{id}`` and the batch route give, followed by the
same disclosure rules the agent applies to every other entity it reads.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from backend.core.agent.agent_disclosure import agent_entity_views, agent_hidden_ids
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_visibility import entities_by_id

if TYPE_CHECKING:
    from backend.api.ontology.entity_ref_reads import RefAnswer

_MAX_ENTITY_IDS = 50


def parse_entity_ids(value: Any) -> list[uuid.UUID] | dict[str, Any]:
    """The requested ids in order, or the error to return."""

    if value is None:
        return []
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return {"error": "entity_ids must be an array of entity UUID strings"}
    if len(value) > _MAX_ENTITY_IDS:
        return {"error": f"entity_ids accepts at most {_MAX_ENTITY_IDS} values"}
    parsed: list[uuid.UUID] = []
    for raw in value:
        try:
            parsed.append(uuid.UUID(str(raw)))
        except (TypeError, ValueError, AttributeError):
            return {"error": f"invalid entity UUID: {raw!r}"}
    return list(dict.fromkeys(parsed))


def _agent_visible_answers(
    session: Any, project_id: uuid.UUID, answers: Sequence[RefAnswer]
) -> list[RefAnswer]:
    """The resolver's answers with everything the agent may not disclose taken out.

    The agent withholds records its operation rules deny, on top of what the
    caller can read, so a ref must not name one: a requested id the agent may not
    read answers ``not_found``, a redirect to a survivor it may not read answers
    ``not_found``, and a tombstone's successor it may not read becomes ``None``.
    """

    # Only ids that name a row can be judged: a deleted id has no row to restrict,
    # and the resolver already served its tombstone only to a reader of the entity.
    named = {
        entity_id
        for answer in answers
        for entity_id in (
            (answer.requested_id, answer.entity_id)
            if answer.status in ("live", "redirect")
            else (answer.successor_id,)
        )
        if entity_id is not None
    }
    hidden = agent_hidden_ids(session, project_id, AssetKind.ENTITY, named) if named else set()
    visible: list[RefAnswer] = []
    for answer in answers:
        if answer.status in ("live", "redirect") and (
            answer.requested_id in hidden or answer.entity_id in hidden
        ):
            visible.append(replace(answer, status="not_found", entity_id=None, reason=None))
        elif answer.status == "tombstone" and answer.successor_id in hidden:
            visible.append(replace(answer, successor_id=None))
        else:
            visible.append(answer)
    return visible


def agent_answers(
    session: Any,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
) -> list[RefAnswer]:
    """What each id resolves to for the person, minus what the agent may not disclose.

    One resolver call, then the agent's withholding: both agent by-id reads start here.
    """

    # Deferred: backend.api imports back into the agent package, so a module-level
    # import here is a cycle.
    from backend.api.ontology.entity_ref_reads import answer_refs

    answers = answer_refs(
        session, project_id=project_id, tenant_id=tenant_id, entity_ids=entity_ids, listed=False
    )
    return _agent_visible_answers(session, project_id, answers)


def read_entity_refs(
    session: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
) -> tuple[list[Any], dict[uuid.UUID, dict[str, Any]], list[dict[str, Any]]]:
    """Entities the agent may disclose, their views, and one ref per requested id."""

    answers = agent_answers(session, project_id, tenant_id, entity_ids)
    row_ids = list(
        dict.fromkeys(
            answer.entity_id
            for answer in answers
            if answer.status in ("live", "redirect") and answer.entity_id is not None
        )
    )
    rows = entities_by_id(session, row_ids)
    views = agent_entity_views(session, project_id, rows)
    entities = [row for row in rows if row.id in views]
    refs = [
        (
            replace(answer, status="not_found", entity_id=None)
            if answer.status in ("live", "redirect") and answer.entity_id not in views
            else answer
        ).json_wire()
        for answer in answers
    ]
    return entities, views, refs


__all__ = ["agent_answers", "parse_entity_ids", "read_entity_refs"]
