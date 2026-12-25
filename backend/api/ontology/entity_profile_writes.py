"""Manual entity profile edits.

Inside a branch an edit to a Main-owned entity forks it first: the caller's id
resolves to the branch's working copy when one exists, and the write lands on
that copy, so Main is untouched until the branch merges.
"""

import uuid
from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_capability,
)
from backend.api.ontology.entity_profile_schemas import EntityProfileEditResponse
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
)
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.current_edit import write_current_profile_patch
from backend.modules.ontology.entity_profiles.current_response import current_profile_edit_response
from backend.modules.ontology.entity_profiles.manual_edits import (
    record_manual_profile_edit,
)
from backend.modules.ontology.entity_profiles.override_patch import profile_override_patch
from backend.modules.ontology.entity_profiles.service import (
    entity_profile_to_public_dict,
    require_profile_write,
)
from backend.modules.ontology.entity_profiles.visibility import visible_profile_properties
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.property_writes.relationship_hints import (
    HintSource,
    relationship_hints,
)
from backend.modules.ontology.property_writes.schema import write_schemas_by_type
from backend.modules.ontology.property_writes.values import PropertyWriteError
from backend.modules.ontology.property_writes.write_plan import (
    PropertyWritePlan,
    WriteContext,
    kept_shadow_clears,
    kept_shadow_message,
    prepare_property_write,
    storage_report,
    write_dated_values,
)
from backend.modules.ontology.source_writeback.scope import (
    SourceWritebackRefused,
    note_manual_edit,
)
from backend.modules.permissions.data_access.operation_gate import (
    FieldWriteRefused,
    OperationRefused,
)

router = APIRouter()


class EntityProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=512)
    summary: str | None = Field(default=None, max_length=4000)
    aliases: list[str] | None = Field(default=None, max_length=100)
    properties: dict[str, Any] | None = Field(default=None)
    corrects: list[str] | None = Field(
        default=None,
        max_length=200,
        description=(
            "Properties whose new value fixes a mistake in the value they replace. A flat "
            "value that would replace a different one is refused unless named here: a fact "
            "that changed over time is written dated instead, so the earlier value is kept."
        ),
    )


@router.patch(
    "/entities/{entity_id}/profile",
    summary="Update an entity's profile",
    response_model=documented(EntityProfileEditResponse),
)
def update_entity_profile(
    entity_id: uuid.UUID,
    body: EntityProfileUpdate,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Update an entity's display name, summary, aliases, or properties.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; a flat
    value is refused with 422. Links to other records are relationships with
    valid_from/valid_to (create_relationship), not text properties. `stored`
    reports what landed as properties and what as dated observations; `hints`
    flags text values that name another record.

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

    return apply_entity_profile_update(entity_id, body, user, with_hints=True)


def apply_entity_profile_update(
    entity_id: uuid.UUID,
    body: EntityProfileUpdate,
    user: AuthUser,
    *,
    with_hints: bool,
    session: Session | None = None,
    deferred_audits: list[str] | None = None,
    property_sources: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The profile edit behind the single and bulk routes, every gate included.

    ``with_hints`` is false for the bulk route, which computes relationship
    hints once for the whole batch instead of one query per item. Undeclared
    property hints need no query and are always returned.

    Given ``session`` and ``deferred_audits``, the edit runs in the caller's
    transaction: the audit event is flushed, not committed, and its id is
    appended so the caller commits the edit with its own writes and then
    delivers the event (``enqueue_delivery``).

    ``property_sources`` names properties whose value came from somewhere other
    than the editor (a verified document passage, say): each maps to the
    provenance source fields recorded in place of the entity, whether the value
    is flat or dated (see ``record_manual_profile_edit``).
    """

    if (session is None) != (deferred_audits is None):
        raise ValueError("Pass session and deferred_audits together")
    with nullcontext(session) if session is not None else get_session() as session:
        # A branch that already forked this entity holds it under a new id; the
        # caller may still pass the Main id it read, and must reach the copy.
        entity = visible_scoped_row_or_none(session, Entity, entity_id)
        if entity is None:
            raise HTTPException(status_code=404, detail="Entity not found")
        verify_project_capability(session, entity.project_id, user, "ontology.data.write")
        # A caller GET /entities/{id} hides the entity from, or who may not write
        # the record, cannot edit it; each refusal is the missing-entity 404, and
        # comes before any write. A property-level write restriction answers 403
        # below, naming only the properties the caller sent.
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="write",
            not_found_detail="Entity not found",
        )
        # The echo is the whole profile, so it answers to GET's content controls.
        enforce_entity_content_read(
            session,
            entity.project_id,
            user,
            asset_kind=AssetKind.ENTITY.value,
            asset_id=entity.id,
        )
        if (
            body.display_name is None
            and body.summary is None
            and body.aliases is None
            and body.properties is None
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="At least one profile field is required",
            )
        split = _split_profile_properties(session, entity, body.properties, body.corrects)
        try:
            # Editing a Main-owned entity from a branch must not assign the Main
            # row: fork it (and its adjacent edges) into the branch first.
            entity = ensure_branch_entity(session, entity)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        kept_shadows = kept_shadow_clears(split.flat, entity)
        if kept_shadows:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=" ".join(kept_shadow_message(name) for name in kept_shadows),
            )
        # A request carrying only dated values writes no flat override at all.
        flat_properties = (
            None if body.properties is None or (split.dated and not split.flat) else split.flat
        )
        actor_id = parse_actor(user)
        previous_display_name = entity.canonical_name
        previous_summary = entity.context_summary
        previous_aliases = list(entity.aliases or [])
        previous_properties = dict(entity.properties or {})
        try:
            if split.dated:
                # Dated values skip the overrides writer, so they answer its
                # property write gate here, before anything is written.
                require_profile_write(session, entity, split.dated)
            # Before the overrides write, so the profile it materializes and
            # echoes already carries the new latest value of each series.
            observations = write_dated_values(
                session,
                entity=entity,
                split=split,
                actor_id=actor_id,
                surface="update_entity_profile",
            )
            patch = profile_override_patch(
                entity,
                actor_id=actor_id,
                display_name=body.display_name,
                summary=body.summary,
                aliases=body.aliases,
                properties=flat_properties,
            )
            profile = write_current_profile_patch(session, entity, user, patch, actor_id=actor_id)
        except FieldWriteRefused:
            raise
        except OperationRefused as exc:
            # 403, not 422: the request is well formed and the caller is known --
            # they are simply not entitled to these properties. The message names
            # the properties, which the caller already supplied, and never a value.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_restricted_properties_detail(body.properties or {}),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        # Written back to the source cells the edited values came from, before
        # the caller commits; a refusal leaves both sides as they were.
        try:
            source_writeback = note_manual_edit(
                session,
                entity,
                flat=flat_properties,
                dated={name: split.value_types[name] for name in split.dated},
                previous=previous_properties,
                actor_id=actor_id,
            )
        except SourceWritebackRefused as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail()) from exc
        # The echo is a read of the whole profile, not just the edited fields,
        # so it is filtered exactly as GET /entities/{id} filters it.
        if profile is None:
            payload = current_profile_edit_response(session, entity)
        else:
            visible_properties = visible_profile_properties(
                session, entity=entity, profile_properties=profile.profile_properties
            )
            payload = entity_profile_to_public_dict(
                profile,
                properties=visible_properties,
                withheld=frozenset(profile.profile_properties or {})
                - frozenset(visible_properties),
            )
        manual_edit_fields: dict[str, Any] = {}
        if body.display_name is not None:
            manual_edit_fields.update(
                previous_display_name=previous_display_name,
                display_name=body.display_name,
            )
        if body.summary is not None:
            manual_edit_fields.update(
                previous_summary=previous_summary,
                summary=body.summary,
            )
        if body.aliases is not None:
            manual_edit_fields.update(
                previous_aliases=previous_aliases,
                aliases=list(body.aliases),
            )
        projection_run_id: uuid.UUID | None = None
        fingerprints: dict[str, dict[str, Any]] = {}
        # Dated values carry their own observation provenance; an edit made of
        # nothing else has no flat field to record, unless a dated value names
        # its own source, which is recorded on its latest value.
        recorded_properties = {
            **{
                name: split.dated[name][-1].value
                for name in property_sources or {}
                if split.dated.get(name)
            },
            **(flat_properties or {}),
        }
        if manual_edit_fields or recorded_properties:
            projection_run_id, fingerprints = record_manual_profile_edit(
                session,
                entity=entity,
                actor_id=actor_id,
                actor_email=user.email,
                previous_properties=previous_properties,
                properties=recorded_properties or None,
                property_sources=property_sources,
                **manual_edit_fields,
            )
        from backend.core.ops.audit_log import record_event

        audit_id = record_event(
            session=session,
            event_type="ontology.entity_profile.update",
            actor=user,
            target_type="entity",
            target_id=str(entity.id),
            details={
                "project_id": str(entity.project_id),
                "projection_run_id": str(projection_run_id) if projection_run_id else None,
                "fields": [
                    field
                    for field, value in {
                        "display_name": body.display_name,
                        "summary": body.summary,
                        "aliases": body.aliases,
                        "properties": body.properties,
                    }.items()
                    if value is not None
                ],
                "property_names": sorted((flat_properties or {}).keys()),
                "temporal_property_names": sorted(split.dated),
                "value_fingerprints": fingerprints,
            },
            required=True,
            defer_commit=deferred_audits is not None,
        )
        if deferred_audits is not None and audit_id is not None:
            deferred_audits.append(audit_id)
        payload["stored"] = storage_report(split, observations)
        payload["source_writeback"] = source_writeback
        payload["hints"] = (
            relationship_hints(
                session,
                project_id=entity.project_id,
                tenant_id=entity.tenant_id,
                sources=[HintSource(entity.id, entity.canonical_name, body.properties or {})],
            )
            if with_hints and body.properties
            else []
        )
        return payload


def _restricted_properties_detail(properties: dict[str, Any]) -> str:
    names = ", ".join(repr(name) for name in sorted(properties))
    if not names:
        return "this record is restricted and cannot be edited"
    return f"one or more of the properties {names} is restricted and cannot be edited"


def _split_profile_properties(
    session: Any,
    entity: Entity,
    properties: dict[str, Any] | None,
    corrects: list[str] | None,
) -> PropertyWritePlan:
    """Check the edit's properties against the entity type (422 on a refusal)."""

    if not properties:
        return PropertyWritePlan(flat=dict(properties or {}))
    schema = write_schemas_by_type(
        session,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        entity_types=[entity.entity_type],
        property_names=properties.keys(),
    ).get(entity.entity_type)
    try:
        return prepare_property_write(
            properties,
            schema,
            context=WriteContext(
                entity_type=entity.entity_type,
                project_id=entity.project_id,
                entity_id=entity.id,
                current=entity.properties or {},
                corrects=frozenset(name.strip() for name in corrects or []),
            ),
        )
    except PropertyWriteError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
