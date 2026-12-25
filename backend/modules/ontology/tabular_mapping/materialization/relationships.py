"""Relationship write helpers for tabular ontology materialization."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import bindparam, or_, update
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import make_transient_to_detached
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.operations.object_state import ensure_branch_relationship
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    generated_entity_projection_column_values,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    _EntityEndpointRef,
    _tenant_filter,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_write,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _chunked_uuids
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    PendingTabularRelationship,
    TabularRelationshipRef,
    append_relationship_insert_value,
    pending_tabular_relationship,
)


def _upsert_tabular_relationship(
    session: Session,
    *,
    project_id: uuid.UUID,
    from_entity: Entity | _EntityEndpointRef,
    to_entity: Entity | _EntityEndpointRef,
    relationship_type: str,
    properties: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
    skip_existing_lookup: bool,
    pending_new_relationships: list[EntityRelationship] | None = None,
    pending_new_relationship_values: list[dict[str, Any]] | None = None,
    pending_new_relationship_edges: list[PendingTabularRelationship] | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    widen_interval: bool = False,
) -> TabularRelationshipRef:
    # The source is always this mapping's own entity. The target may belong to
    # another project of the tenant when the mapping names it (validated when the
    # run opens, see ``tabular_mapping.foreign_targets``); the tenant check below
    # still applies to it.
    if from_entity.project_id != project_id:
        raise MappingValidationError(
            "relationship endpoint does not belong to ontology write project_id"
        )
    endpoint_tenant_ids = {
        tenant_id
        for tenant_id in (from_entity.tenant_id, to_entity.tenant_id)
        if tenant_id is not None
    }
    if len(endpoint_tenant_ids) > 1:
        raise MappingValidationError("relationship endpoints belong to different tenants")
    endpoint_tenant_id = next(iter(endpoint_tenant_ids), None)
    if endpoint_tenant_id is not None and projection_envelope.tenant_id != endpoint_tenant_id:
        raise MappingValidationError(
            "projection envelope tenant_id does not match relationship endpoint tenant_id"
        )
    relationship_tenant_id = endpoint_tenant_id or projection_envelope.tenant_id
    cache_key = (from_entity.id, to_entity.id, relationship_type)
    edge = relationship_cache.get(cache_key)
    drained_pending = isinstance(edge, PendingTabularRelationship) and edge.persisted
    if drained_pending:
        # An earlier batch drained this buffered edge; mutating the dataclass
        # no longer reaches the database. Load the stored row so this row's
        # interval/property change flushes as an UPDATE.
        edge = None
    edge_created = False
    cache_knows_absent = isinstance(
        relationship_cache, ExistingRelationshipCache
    ) and relationship_cache.known_absent(cache_key)
    if edge is None and (drained_pending or (not skip_existing_lookup and not cache_knows_absent)):
        stmt = (
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project_id)
            .where(col(EntityRelationship.from_entity_id) == from_entity.id)
            .where(col(EntityRelationship.to_entity_id) == to_entity.id)
            .where(col(EntityRelationship.relationship_type) == relationship_type)
            .limit(1)
        )
        stmt = _tenant_filter(stmt, EntityRelationship, projection_envelope.tenant_id)
        edge = session.scalars(stmt).first()
        if edge is None and drained_pending:
            raise RuntimeError("drained tabular relationship is missing from the database")
    if edge is None:
        edge_created = True
        if pending_new_relationship_values is not None:
            edge = pending_tabular_relationship(
                project_id=project_id,
                tenant_id=relationship_tenant_id,
                from_entity_id=from_entity.id,
                to_entity_id=to_entity.id,
                relationship_type=relationship_type,
                properties=properties,
                projection_envelope=projection_envelope,
                valid_from=valid_from,
                valid_to=valid_to,
            )
            append_relationship_insert_value(pending_new_relationship_values, edge)
            if pending_new_relationship_edges is not None:
                pending_new_relationship_edges.append(edge)
        else:
            edge = EntityRelationship(
                project_id=project_id,
                project_branch_id=projection_envelope.project_branch_id,
                tenant_id=relationship_tenant_id,
                from_entity_id=from_entity.id,
                to_entity_id=to_entity.id,
                relationship_type=relationship_type,
                properties=properties,
                valid_from=valid_from,
                valid_to=valid_to,
            )
    else:
        if not isinstance(edge, PendingTabularRelationship):
            # Inside a checked-out branch the scope overlay hands back Main's
            # edge. Mutating it in place trips the branch write guard partway
            # through a run that has already processed thousands of rows, so
            # take the branch's own copy before touching anything.
            edge = ensure_branch_relationship(session, edge)
        if edge.tenant_id is not None and edge.tenant_id != relationship_tenant_id:
            raise MappingValidationError(
                "existing relationship tenant_id does not match ontology write tenant_id"
            )
        if edge.tenant_id is None:
            edge.tenant_id = relationship_tenant_id
        # The mapping is the authority for its own edge's interval: a re-run
        # with corrected interval columns must repair the stored bounds, and
        # an interval-less mapping must not clear bounds someone else set.
        # WITHIN one run, repeated rows for the same edge WIDEN the window
        # (union) - many rows describing one tenure are one fact spanning
        # them all - while the run's first touch replaces stored bounds so
        # repair still works across runs.
        if (valid_from, valid_to) != (None, None) and not isinstance(
            edge, PendingTabularRelationship
        ):
            if widen_interval:
                widened_from = (
                    None
                    if valid_from is None or edge.valid_from is None
                    else min(valid_from, edge.valid_from)
                )
                widened_to = (
                    None
                    if valid_to is None or edge.valid_to is None
                    else max(valid_to, edge.valid_to)
                )
                valid_from, valid_to = widened_from, widened_to
            if (edge.valid_from, edge.valid_to) != (valid_from, valid_to):
                edge.valid_from = valid_from
                edge.valid_to = valid_to
                _track_edge_mutation(session, edge)
    if edge_created and not isinstance(edge, PendingTabularRelationship):
        projection_values = generated_entity_projection_column_values(
            projection_envelope,
            relationship_id=edge.id,
        )
        projection_values["output_locator"] = None
        for key, value in projection_values.items():
            setattr(edge, key, value)
    if (
        widen_interval
        and isinstance(edge, PendingTabularRelationship)
        and (valid_from, valid_to) != (None, None)
    ):
        edge.valid_from = (
            None
            if valid_from is None or edge.valid_from is None
            else min(valid_from, edge.valid_from)
        )
        edge.valid_to = (
            None if valid_to is None or edge.valid_to is None else max(valid_to, edge.valid_to)
        )
        edge.sync_interval_to_insert_value()
    if edge_created and isinstance(edge, PendingTabularRelationship):
        pass
    elif edge_created and pending_new_relationships is not None:
        pending_new_relationships.append(cast(EntityRelationship, edge))
    elif edge_created:
        session.add(edge)
    relationship_cache[cache_key] = edge
    return edge


def _track_edge_mutation(session: Session, edge: EntityRelationship) -> None:
    """Register an in-place edge mutation with the session - unless the edge
    is a TRANSIENT object buffered in ``pending_new_relationships``.

    A transient edge is inserted by ``bulk_save_objects`` at drain time, which
    reads its (mutated) attributes then; ``session.add`` on it would make the
    drain's ``flush`` insert the SAME primary key a second time. A game whose
    hosting-team FK repeats its home-team FK trips this on every row.
    """
    state = sa_inspect(edge)
    if state is not None and state.transient:
        return
    session.add(edge)


def persist_new_tabular_relationships(
    session: Session,
    *,
    relationships: list[EntityRelationship],
) -> int:
    if not relationships:
        return 0
    # bulk_save_objects bypasses the flush hook that renews input receipts, so
    # the run's exact receipts are taken here; without them a mapping's new
    # links are kept without access evidence and grant nothing.
    with materialization_input_write(
        session, "relationship", [relationship.id for relationship in relationships]
    ):
        session.bulk_save_objects(relationships)
    # bulk_save_objects leaves the objects transient while their rows now
    # exist. They stay in the relationship cache, so a later batch that
    # widens one must see a detached row: session.add then flushes an UPDATE
    # instead of _track_edge_mutation dropping the change as an unsaved insert.
    for relationship in relationships:
        make_transient_to_detached(relationship)
    if not is_main_owned(relationships[0], session):
        from backend.modules.project_branches.created_changes import record_created_branch_changes

        first = relationships[0]
        record_created_branch_changes(
            session,
            project_id=first.project_id,
            tenant_id=first.tenant_id,
            rows=[
                {
                    "resource_kind": "relationship",
                    "resource_id": relationship.id,
                    "display_name": relationship.relationship_type,
                    "details": {
                        "from_entity_id": relationship.from_entity_id,
                        "to_entity_id": relationship.to_entity_id,
                        "relationship_type": relationship.relationship_type,
                    },
                }
                for relationship in relationships
            ],
        )
    return len(relationships)


_RUN_SCOPED_COLUMNS = frozenset({"updated_at", "projection_run_id", "source_materialization_id"})


def _column(key: str) -> Any:
    return col(getattr(EntityRelationship, key))


def _bulk_update_relationship_projection_columns(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    relationship_ids: set[uuid.UUID],
    projection_envelope: ProjectionEnvelope,
) -> None:
    if not relationship_ids:
        return
    values = {
        "projection_run_id": projection_envelope.run_id,
        "source_asset_kind": projection_envelope.source.asset_kind.value,
        "source_asset_id": projection_envelope.source.asset_id,
        "source_materialization_id": projection_envelope.source.materialization_id,
        "source_locator": projection_envelope.source.locator,
        "projector_id": projection_envelope.projector_id,
        "write_scope": projection_envelope.write_scope,
        "confidence": projection_envelope.confidence,
        "review_status": projection_envelope.review_status,
        "updated_at": utcnow(),
    }
    # An unchanged source row leaves the edge as it is: the run ids are new on
    # every run, and the edge keeps the run that last changed it, as entities do.
    # Typed binds compare a None locator as the JSON null the column stores;
    # a bare None renders IS DISTINCT FROM NULL, which every stored row matches.
    stable = {key: value for key, value in values.items() if key not in _RUN_SCOPED_COLUMNS}
    for relationship_id_chunk in _chunked_uuids(relationship_ids, 5000):
        stmt = (
            update(EntityRelationship)
            .where(col(EntityRelationship.id).in_(relationship_id_chunk))
            .where(col(EntityRelationship.project_id) == projection_envelope.project_id)
            .where(
                or_(
                    *(
                        _column(key).is_distinct_from(
                            bindparam(f"stable_{key}", value, type_=_column(key).type)
                        )
                        for key, value in stable.items()
                    )
                )
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        stmt = _tenant_filter(stmt, EntityRelationship, tenant_id)
        with materialization_input_write(session, "relationship", relationship_id_chunk):
            session.execute(stmt)
