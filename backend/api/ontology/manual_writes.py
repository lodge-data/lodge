"""Manual ontology graph write endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.files.access import require_citable_files
from backend.api.ontology.entity_read_policy import enforce_entity_content_read
from backend.api.ontology.entity_schemas import EntityWriteResult
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.reserved_properties import (
    reject_reserved_properties,
)
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.asset_graph.assets.network_graph_projection import (
    refresh_network_projection_after_write,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_evidence import (
    cite_entity_evidence_files,
    require_project_files,
)
from backend.modules.ontology.entity_names import (
    find_active_entity_id_by_name,
    normalize_entity_name,
)
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.identifier_claims.manual_identifiers import (
    MAX_ENTITY_IDENTIFIERS,
    EntityIdentifierInput,
    IdentifierConflictError,
    IdentifierUnavailableError,
    find_or_lock_identified_entity,
    normalize_manual_identifiers,
    record_manual_identifier_claims,
)
from backend.modules.ontology.identity_resolution.claims.write_locks import (
    acquire_entity_name_lock,
)
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.property_writes.relationship_hints import (
    HintSource,
    relationship_hints,
)
from backend.modules.ontology.property_writes.schema import write_schemas_by_type
from backend.modules.ontology.property_writes.values import PropertyWriteError
from backend.modules.ontology.property_writes.write_plan import (
    WriteContext,
    prepare_property_write,
    storage_report,
    write_dated_values,
)
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)

router = APIRouter()
_OBJECT_SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": True}


def _reject_reserved(cls: type[BaseModel], value: dict[str, Any]) -> dict[str, Any]:
    """A reserved key in a request body is a client error, not a 500.

    The registry writers refuse it too, which is what covers extraction and every
    other caller; rejecting here turns it into a 422 with a message instead of an
    unhandled ValueError.
    """
    reject_reserved_properties(value)
    return value


class EntityCreateRequest(BaseModel):
    project_id: uuid.UUID
    entity_type: str = Field(min_length=1, max_length=128)
    canonical_name: str = Field(min_length=1, max_length=512)
    properties: dict[str, Any] = Field(default_factory=dict)
    context_summary: str = Field(default="", max_length=4000)
    # Project files (a receipt photo, a signed PDF) recorded as the new
    # object's media evidence in the same write.
    evidence_file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    # External keys that make the create idempotent: when an active claim for
    # any of them names a live entity of this type, that entity is returned.
    identifiers: list[EntityIdentifierInput] = Field(
        default_factory=list, max_length=MAX_ENTITY_IDENTIFIERS
    )

    _reject_reserved_properties = field_validator("properties")(classmethod(_reject_reserved))


def _refuse_same_name_duplicate(
    session: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    name: str,
    user: AuthUser,
    authz: Any,
) -> None:
    """Refuse a create, without identifiers, that names an existing entity of the type.

    A second record for the same real-world thing splits its history and
    relationships. Without identifiers the name is the only evidence of
    identity, so a match ignoring case and spacing is the same entity: update
    it. A different one with the same name is created by passing identifiers
    that tell the two apart. Like an identifier match, the existing entity is
    named only to a caller who may read it.
    """

    # Held until COMMIT: a concurrent create of the same name waits here and
    # then finds this one's entity instead of creating a second.
    try:
        acquire_entity_name_lock(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=entity_type,
            normalized_name=normalize_entity_name(name),
        )
    except TimeoutError as exc:
        # Another create of this name held it past the wait; retry.
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE) from exc
    existing = find_active_entity_id_by_name(
        session, project_id=project_id, tenant_id=tenant_id, entity_type=entity_type, name=name
    )
    if existing is None:
        return
    message = (
        f"An entity of type {entity_type!r} named {name!r} already exists, so a second one is "
        "refused. Update it (update_entity_profile) instead. If this is a different "
        "real-world one with the same name, pass identifiers that tell the two apart."
    )
    try:
        # The caller's write gate on the existing record: refused (unreadable or
        # write-restricted) answers without naming it.
        require_operation(session, project_id, AssetKind.ENTITY, existing, "write")
    except OperationRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": message, "entity_ids": []},
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"message": message, "entity_ids": [str(existing)]},
    )


@router.post(
    "/entities",
    status_code=status.HTTP_201_CREATED,
    summary="Create an entity",
    response_model=documented(EntityWriteResult),
    responses={
        200: {"model": EntityWriteResult, "description": "`identifiers` matched; returned as is."},
        409: {
            "description": "`identifiers` name more than one existing entity.",
            "content": {"application/json": {"schema": _OBJECT_SCHEMA}},
        },
    },
)
def create_entity_manual(
    body: EntityCreateRequest,
    response: Response,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Create a project ontology entity, or return the one its identifiers name.

    With `identifiers`, the create is idempotent per entity type and branch: a
    re-run returns the existing entity with 200 and `created: false`, without
    changing it. Patch the entity's profile to update it. Without identifiers, a
    name that matches an existing entity of the type (ignoring case) is refused
    with 409 naming it: update that one, or pass identifiers for a different
    real-world entity with the same name.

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
    """

    entity_type = body.entity_type.strip().lower()
    canonical_name = body.canonical_name.strip()
    with get_session() as session:
        authz = verify_project_capability(session, body.project_id, user, "ontology.data.write")
        tenant_id = get_project_tenant_id(session, body.project_id)
        type_row = session.scalar(
            select(EntityTypeDefinition)
            .where(EntityTypeDefinition.project_id == body.project_id)
            .where(EntityTypeDefinition.name == entity_type)
            .where(col(EntityTypeDefinition.deprecated_at).is_(None))
        )
        if type_row is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown active entity type {entity_type!r} for this project",
            )
        try:
            split = prepare_property_write(
                body.properties,
                write_schemas_by_type(
                    session,
                    project_id=body.project_id,
                    tenant_id=tenant_id,
                    entity_types=[entity_type],
                    property_names=(body.properties or {}).keys(),
                ).get(entity_type),
                context=WriteContext(entity_type=entity_type, project_id=body.project_id),
            )
        except PropertyWriteError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        actor_id = parse_actor(user)
        require_citable_files(session, body.project_id, body.evidence_file_ids, user, authz)
        try:
            evidence_file_ids = require_project_files(
                session, body.project_id, body.evidence_file_ids
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        identifiers = normalize_manual_identifiers(body.identifiers)
        try:
            existing = find_or_lock_identified_entity(
                session,
                tenant_id=tenant_id,
                project_id=body.project_id,
                entity_type=entity_type,
                identifiers=identifiers,
            )
        except IdentifierUnavailableError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except IdentifierConflictError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"message": str(exc), "entity_ids": [str(i) for i in exc.entity_ids]},
            ) from exc
        except TimeoutError as exc:
            # Another writer held one of these identifiers past the wait; retry.
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE) from exc
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return _matched_entity(session, existing, user=user, authz=authz)
        if not identifiers:
            _refuse_same_name_duplicate(
                session,
                project_id=body.project_id,
                tenant_id=tenant_id,
                entity_type=entity_type,
                name=canonical_name,
                user=user,
                authz=authz,
            )
        # The created echo is a read, so it answers to GET's content controls.
        enforce_entity_content_read(
            session, body.project_id, user, asset_kind=AssetKind.ENTITY.value
        )
        manual_write_id = uuid.uuid4()
        projection_run, envelope = start_projection_run(
            session,
            tenant_id=tenant_id,
            project_id=body.project_id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=manual_write_id,
            trigger_kind="manual_entity_create",
            projector_id=GRAPH_FACT_MANUAL_PROJECTOR_ID,
            write_scope=f"{GRAPH_FACT_MANUAL_PROJECTOR_ID}:entity:{manual_write_id}",
            actor_id=actor_id,
            review_status=REVIEW_STATUS_MANUAL_ASSERTED,
            metadata={
                "manual_write_id": str(manual_write_id),
                "entity_type": entity_type,
            },
            stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
        )
        entity = create_entity(
            session,
            body.project_id,
            entity_type,
            canonical_name,
            properties=split.flat,
            context=body.context_summary,
            projection_envelope=envelope,
            actor_id=actor_id,
        )
        try:
            record_manual_identifier_claims(
                session, entity=entity, identifiers=identifiers, projection_envelope=envelope
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        # A new record's access is decided by classification: it is held from
        # every reader until its rules apply, so no row predicate runs here.
        cite_entity_evidence_files(session, entity, evidence_file_ids, actor_id=actor_id)
        try:
            observations = write_dated_values(
                session, entity=entity, split=split, actor_id=actor_id, surface="create_entity"
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        # An operational object enters its initial state now, as one created by
        # an operation or materialized from a table does, so the rules that
        # start its lifecycle fire. Those rules can run operations, so only a
        # caller who may propose operations starts it.
        lifecycle = type_row.operational_config or {}
        if (
            lifecycle.get("enabled")
            and lifecycle.get("initial_state")
            and lifecycle.get("states")
            and "operation.run.propose" in authz.capabilities
        ):
            ensure_object_state(session, entity, actor_kind="user", actor_id=actor_id)
        complete_projection_run(
            session,
            projection_run,
            metadata={"entity_id": str(entity.id), "manual_create": True},
        )
        # The map and graph draw from a precomputed projection; queue its
        # rebuild with the write so the new entity appears without a manual
        # rebuild. Failures are logged and never fail the write.
        refresh_network_projection_after_write(
            session, project_id=body.project_id, source="manual_entity_create"
        )
        # Build the response inside the creating transaction: the audit write
        # below commits, and a record of a classified type is then held from
        # every reader, its creator included, until the governance pass
        # classifies it.
        rendered = _entity_echo(session, entity)
        stored = storage_report(split, observations)
        hints = relationship_hints(
            session,
            project_id=body.project_id,
            tenant_id=tenant_id,
            sources=[HintSource(entity.id, entity.canonical_name, body.properties)],
        )
        record_event(
            session=session,
            event_type="ontology.entity.manual_create",
            actor=user,
            target_type="entity",
            target_id=str(entity.id),
            details={
                "project_id": str(body.project_id),
                "entity_type": entity_type,
                "projection_run_id": str(projection_run.id),
                "created": True,
                "identifiers": [i.namespace_name for i in identifiers],
                "temporal_property_names": sorted(split.dated),
            },
        )
        session.commit()
        return {
            **rendered,
            "created": True,
            "stored": stored,
            "hints": hints,
        }


def _matched_entity(session: Any, entity: Entity, *, user: AuthUser, authz: Any) -> dict[str, Any]:
    """Return the matched entity through the read gates ``GET /entities/{id}`` applies."""

    enforce_entity_content_read(
        session, entity.project_id, user, asset_kind=AssetKind.ENTITY.value, asset_id=entity.id
    )
    try:
        require_operation(session, entity.project_id, AssetKind.ENTITY, entity.id, "write")
    except OperationRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="identifiers name an existing entity the caller may not read",
        ) from exc
    record_event(
        session=session,
        event_type="ontology.entity.manual_create_matched",
        actor=user,
        target_type="entity",
        target_id=str(entity.id),
        details={
            "project_id": str(entity.project_id),
            "entity_type": entity.entity_type,
            "created": False,
        },
    )
    rendered = _entity_echo(session, entity)
    session.commit()
    return {**rendered, "created": False}


def _entity_echo(session: Any, entity: Entity) -> dict[str, Any]:
    """The entity as ``GET /entities/{id}`` renders it, for both echoes.

    Protected values the caller may read are rejoined from their policed store;
    values the caller may not read are absent.
    """
    rendered = render_entity(session, entity)
    if rendered is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Entity not found")
    return {**rendered, "created_at": entity.created_at, "updated_at": entity.updated_at}
