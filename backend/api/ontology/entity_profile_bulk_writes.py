"""Bulk manual entity profile edits.

An external agent that adds one property to every person should make one call,
not one per entity. Each item calls ``apply_entity_profile_update``, the function
behind ``PATCH /entities/{id}/profile``, so every gate (branch resolution,
project capability, the canonical record and property write gates, content
read, fork-before-write, provenance, audit) applies per entity
exactly as it does for the single edit, and the two cannot drift.

Each item runs in its own session and transaction, as it would as a separate
request: the single edit's required audit write commits its session, so a
savepoint around it could not scope a failure. An item that succeeds is durable;
an item that fails is rolled back alone and reported, and the rest still apply.
Relationship hints are computed once for the whole batch, after the items.
"""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_profile_writes import (
    EntityProfileUpdate,
    apply_entity_profile_update,
)
from backend.api.ontology.entity_write_report_schemas import EntityWriteHint
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.property_writes.relationship_hints import (
    HintSource,
    relationship_hints,
)

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_PROFILE_BATCH = 500


class EntityProfileBatchItem(EntityProfileUpdate):
    entity_id: uuid.UUID


class EntityProfileBatchRequest(BaseModel):
    items: list[EntityProfileBatchItem] = Field(min_length=1, max_length=MAX_PROFILE_BATCH)

    @field_validator("items")
    @classmethod
    def _entity_ids_are_unique(
        cls, items: list[EntityProfileBatchItem]
    ) -> list[EntityProfileBatchItem]:
        seen: set[uuid.UUID] = set()
        for item in items:
            if item.entity_id in seen:
                raise ValueError(f"duplicate entity_id in one request: {item.entity_id}")
            seen.add(item.entity_id)
        return items


class EntityProfileBatchResult(BaseModel):
    entity_id: uuid.UUID
    ok: bool
    status: int
    error: str | None = None
    profile: dict[str, Any] | None = None


class EntityProfileBatchResponse(BaseModel):
    results: list[EntityProfileBatchResult]
    succeeded: int
    failed: int
    hints: list[EntityWriteHint] = Field(
        default_factory=list,
        description=(
            "Advisory, for the items that succeeded: text property values that name "
            "another record, where a dated relationship is probably meant, and "
            "properties the entity's type does not declare."
        ),
    )


def _apply_item(user: AuthUser, item: EntityProfileBatchItem) -> EntityProfileBatchResult:
    update = EntityProfileUpdate(
        display_name=item.display_name,
        summary=item.summary,
        aliases=item.aliases,
        properties=item.properties,
        corrects=item.corrects,
    )
    try:
        with tenant_scope(get_tenant_id()):
            profile = apply_entity_profile_update(item.entity_id, update, user, with_hints=False)
    except HTTPException as exc:
        return EntityProfileBatchResult(
            entity_id=item.entity_id, ok=False, status=exc.status_code, error=str(exc.detail)
        )
    except Exception:
        logger.exception("bulk profile edit failed for entity %s", item.entity_id)
        return EntityProfileBatchResult(
            entity_id=item.entity_id,
            ok=False,
            status=500,
            error="Internal error applying this profile edit",
        )
    return EntityProfileBatchResult(entity_id=item.entity_id, ok=True, status=200, profile=profile)


def _batch_hints(
    user: AuthUser, items: list[EntityProfileBatchItem], results: list[EntityProfileBatchResult]
) -> list[dict[str, Any]]:
    """Relationship hints for the succeeded items: one lookup per project written."""

    written = {
        uuid.UUID(str(result.profile["entity_id"])): item.properties
        for item, result in zip(items, results, strict=True)
        if result.ok and result.profile and item.properties
    }
    if not written:
        return []
    with get_session() as session:
        rows = session.execute(
            select(Entity.id, Entity.project_id, Entity.tenant_id, Entity.canonical_name).where(
                col(Entity.id).in_(list(written))
            )
        ).all()
        by_project: dict[tuple[uuid.UUID, uuid.UUID | None], list[HintSource]] = {}
        for entity_id, project_id, tenant_id, canonical_name in rows:
            by_project.setdefault((project_id, tenant_id), []).append(
                HintSource(entity_id, canonical_name, written[entity_id] or {})
            )
        hints: list[dict[str, Any]] = []
        for (project_id, tenant_id), sources in by_project.items():
            with tenant_scope(tenant_id):
                # Every item here passed this check already; the hint probe then
                # reads under the caller's row-level security, which decides which
                # matched records a hint may name.
                verify_project_capability(session, project_id, user, "ontology.data.write")
                hints += relationship_hints(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    sources=sources,
                )
        return hints


@router.post(
    "/entities/profiles/batch",
    summary="Update many entity profiles",
    response_model=EntityProfileBatchResponse,
)
def update_entity_profiles_batch(
    body: EntityProfileBatchRequest,
    user: AuthUser = Depends(get_current_user),
) -> EntityProfileBatchResponse:
    """Update display names, summaries, aliases, or properties of up to 500 entities.

    The response is 200 with one result per item, in request order: a missing,
    unreadable, denied, or invalid item reports its own status and error and
    never blocks the others. A malformed request body, a duplicate entity id, or
    more than 500 items is rejected whole with 422.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; an item
    with a flat value for one fails with 422 and the others still apply. Links to
    other records are relationships with valid_from/valid_to
    (create_relationship), not text properties.

    Values are checked against each declared property type: unambiguous values are
    normalized (numeric strings to numbers, true/false to booleans, dates to ISO 8601,
    geometry to WKT) and anything else is refused with 422. A property the type does
    not declare is refused: declare it first (update_entity_type), stating whether it
    changes over time. A name an active spreadsheet mapping writes onto the type, or
    one the edited record already holds, is not new and is accepted.

    A flat value that would replace a different value the entity already holds
    is refused with 422 unless the property is listed in `corrects`: list it when
    the old value was a mistake. When the fact changed over time, make the
    property temporal and write the new value dated instead, so the old one is
    kept as history.
    """

    results = [_apply_item(user, item) for item in body.items]
    succeeded = sum(1 for result in results if result.ok)
    return EntityProfileBatchResponse(
        results=results,
        succeeded=succeeded,
        failed=len(results) - succeeded,
        hints=[
            EntityWriteHint.model_validate(hint)
            for hint in [
                *(h for r in results if r.ok and r.profile for h in r.profile.get("hints", [])),
                *_batch_hints(user, body.items, results),
            ]
        ],
    )
