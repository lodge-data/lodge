"""Canonical-component provenance reads for ontology entities."""

from __future__ import annotations

import uuid
from contextlib import ExitStack

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.ontology.computed_value_schemas import EntityComputedValues
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
)
from backend.api.ontology.entity_ref_reads import read_entity_ref
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.provenance.document_citations import entity_document_citations
from backend.core.ontology.provenance.properties import list_entity_property_provenance
from backend.core.ontology.provenance.property_sources import entity_property_sources
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.computed_values.status import InputEntity, computed_value_status
from backend.modules.ontology.read_model_entities import active_component_entity_ids
from backend.modules.ontology.source_writeback.ledger import waiting_places
from backend.modules.ontology.source_writeback.verdict import entity_edit_locks
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    withheld_fields,
)

router = APIRouter()


@router.get("/entities/{entity_id}/properties/{property_name}/provenance")
def get_entity_property_provenance(
    entity_id: uuid.UUID,
    property_name: str,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, min_length=1, max_length=256),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Explain which component sources produced one entity property value."""

    with ExitStack() as stack, get_session() as session:
        entity, _redirected = read_entity_ref(
            session, stack, entity_id=entity_id, project_id=None, user=user
        )
        enforce_entity_content_read(
            session,
            entity.project_id,
            user,
            asset_kind="entity",
            asset_id=entity.id,
        )
        # Row-level security admitted the entity and withholds every provenance
        # row of a record whose protected value the caller is not cleared for.
        # A public read also needs the entity's and this property's embed
        # requirement.
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="read",
            properties=[property_name],
            not_found_detail="Property provenance not found",
        )
        try:
            computed = _computed_values(
                session,
                entity,
                property_names=[property_name],
                run_parameters=_may_read_run_parameters(session, entity, user),
            )
            response = list_entity_property_provenance(
                session,
                entity_id=entity.id,
                entity_ids=_component_ids(session, entity),
                tenant_id=entity.tenant_id,
                project_id=entity.project_id,
                project_branch_id=entity.project_branch_id,
                property_name=property_name,
                limit=limit,
                cursor=cursor,
                reader=user,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Whether the value in force was computed, by which run, and whether
        # its inputs changed since; ``None`` when no run produced it.
        response["computed_value"] = computed[0] if computed else None
        return response


@router.get("/entities/{entity_id}/computed-values", response_model=EntityComputedValues)
def get_entity_computed_values(
    entity_id: uuid.UUID,
    property_name: str | None = Query(default=None, min_length=1, max_length=256),
    include_rerun_parameters: bool = Query(default=True),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.
    """

    with ExitStack() as stack, get_session() as session:
        entity, _redirected = read_entity_ref(
            session, stack, entity_id=entity_id, project_id=None, user=user
        )
        enforce_entity_content_read(
            session,
            entity.project_id,
            user,
            asset_kind="entity",
            asset_id=entity.id,
        )
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="read",
            properties=[property_name] if property_name else (),
            not_found_detail="Entity not found",
        )
        values = _computed_values(
            session,
            entity,
            property_names=[property_name] if property_name else None,
            run_parameters=include_rerun_parameters
            and _may_read_run_parameters(session, entity, user),
        )
        return {
            "entity_id": str(entity.id),
            "values": values,
            "stale_count": sum(1 for value in values if value["stale"]),
        }


def _computed_values(
    session: Session,
    entity: Entity,
    *,
    property_names: list[str] | None,
    run_parameters: bool,
) -> list[dict]:
    """Computed-value statuses, minus every property the caller may not read.

    A re-run descriptor carries the producing run's parameters only when
    ``run_parameters`` is set, that is when the caller may read operation runs.
    """

    def input_denials(inputs: list[InputEntity]) -> dict[uuid.UUID, frozenset[str]]:
        # Each input under its own project's rules: a graph snapshot or a
        # pipeline query can read records of other projects.
        by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
        for item in inputs:
            by_project.setdefault(item.project_id, []).append(item.id)
        denials: dict[uuid.UUID, frozenset[str]] = {}
        for project_id, ids in by_project.items():
            denials.update(operation_denials(session, project_id, AssetKind.ENTITY, ids, "read"))
        return denials

    hidden = withheld_fields(session, entity.project_id, AssetKind.ENTITY, [entity.id], "read").get(
        entity.id, frozenset()
    )
    values = computed_value_status(
        session,
        entity=entity,
        entity_ids=_component_ids(session, entity),
        property_names=property_names,
        input_denials=input_denials,
    )
    readable = [value for value in values if value["property_name"] not in hidden]
    if not run_parameters:
        for value in readable:
            if value["rerun"] is not None:
                value["rerun"].pop("parameters", None)
    return readable


def _may_read_run_parameters(session: Session, entity: Entity, user: AuthUser) -> bool:
    """Run parameters are what the operation-run reads show: ``operation.run.read``."""

    authz = resolve_project_authz(session, entity.project_id, user)
    return authz is not None and authz.can("operation.run.read")


@router.get("/entities/{entity_id}/property-sources")
def get_entity_property_sources(
    entity_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Name the source assets behind each of an entity's property values.

    The batch companion of the per-property provenance read: the same entity
    gates. Row-level security withholds the sources of a record whose protected
    value the caller is not cleared for, and a public read leaves out every
    property it may not embed rather than naming it with its sources.
    """

    with ExitStack() as stack, get_session() as session:
        entity, _redirected = read_entity_ref(
            session, stack, entity_id=entity_id, project_id=None, user=user
        )
        enforce_entity_content_read(
            session,
            entity.project_id,
            user,
            asset_kind="entity",
            asset_id=entity.id,
        )
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="read",
            not_found_detail="Entity not found",
        )
        component_ids = _component_ids(session, entity)
        response = entity_property_sources(
            session,
            entity_ids=component_ids,
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
            project_branch_id=entity.project_branch_id,
        )
        # Why each source-backed property cannot be edited in Lodge now: the
        # editors show it read-only with this reason rather than refuse a save.
        response["locked"] = entity_edit_locks(
            session,
            entity_ids=list(component_ids),
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
        )
        # Edits saved in Lodge and queued until Lodge may edit their source.
        response["waiting"] = waiting_places(session, list(component_ids))
        return _without_withheld(session, entity, response)


@router.get("/entities/{entity_id}/document-citations")
def get_entity_document_citations(
    entity_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """The document page and quote behind each of an entity's cited property values.

    The same entity gates as the property-sources read, and the same rule for a
    property the caller may not read: it is left out. A citation of a document
    the caller may not read is left out too and counted in ``withheld_count``.
    A viewer of a published app reads the citations of the documents the app
    releases as evidence.
    """

    with ExitStack() as stack, get_session() as session:
        entity, _redirected = read_entity_ref(
            session, stack, entity_id=entity_id, project_id=None, user=user
        )
        enforce_entity_content_read(
            session,
            entity.project_id,
            user,
            asset_kind="entity",
            asset_id=entity.id,
        )
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="read",
            not_found_detail="Entity not found",
        )
        return entity_document_citations(
            session,
            entity_ids=_component_ids(session, entity),
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
            project_branch_id=entity.project_branch_id,
            reader=user,
            withheld_properties=_withheld_properties(session, entity),
        )


def _component_ids(session, entity) -> list[uuid.UUID]:
    return active_component_entity_ids(
        session,
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
        project_branch_id=entity.project_branch_id,
        entity_id=entity.id,
    )


def _withheld_properties(session, entity) -> frozenset[str]:
    """The properties the caller may not read (a public read's embed requirement
    among them): left out rather than named with their sources."""

    return withheld_fields(session, entity.project_id, AssetKind.ENTITY, [entity.id], "read").get(
        entity.id, frozenset()
    )


def _without_withheld(session, entity, response: dict) -> dict:
    withheld = _withheld_properties(session, entity)
    response["properties"] = {
        name: entries for name, entries in response["properties"].items() if name not in withheld
    }
    for key in ("locked", "waiting"):
        if key in response:
            response[key] = {
                name: value for name, value in response[key].items() if name not in withheld
            }
    return response


__all__ = ["router"]
