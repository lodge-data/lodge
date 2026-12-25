"""Tabular row lineage is one edge per row plus one pin per observing snapshot.

Pinning each snapshot's transaction into the edge locator wrote a new edge for
every row on every re-ingest, hundreds of identical edges per entity on a
frequently synced table. These cover the writer, the fold of edges already written that way,
and trace matching against pins.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.edge_corrections import AssetEdgeCorrection
from backend.models.assets.edges import AssetEdge, AssetEdgeSnapshot, EmitterEnvelope
from backend.models.assets.provenance_operations import AssetUnitProvenance, ProvenanceOperation
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.lineage.trace import _edge_matches_origin_locator, _snapshot_pins
from backend.modules.lineage.trace.traversal import LineageDirection
from backend.modules.lineage.trace.types import TraceLocatorRole
from backend.modules.ontology.lineage_maintenance.asset_edges import (
    fold_tabular_lineage_snapshots,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_lineage import (
    write_tabular_entity_lineage_from_contributions,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _datatable,
    _mapping,
)

pytestmark = pytest.mark.integration


def _transaction(session: Session, project: Project, table_id: uuid.UUID) -> DataTableTransaction:
    transaction = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=table_id,
        transaction_type="snapshot",
        parquet_object_key=f"test/{uuid.uuid4()}.parquet",
        committed_at=utcnow(),
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(transaction)
    session.flush()
    return transaction


def _row_lineage(session: Session, project: Project, user: User, rows: int):
    table = _datatable(session, project, name="Roster", columns=[], row_count=rows)
    mapping = _mapping(
        session, table, entity_type="person", identity_columns=["id"], name_column=None
    )
    run = TabularOntologyMaterializationRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
        actor_id=user.id,
    )
    session.add(run)
    session.flush()
    first = _transaction(session, project, table.id)
    contributions = []
    for index in range(rows):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=f"Athlete {index}",
            properties={},
        )
        session.add(entity)
        session.flush()
        contribution = EntityTabularContribution(
            project_id=project.id,
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            source_transaction_id=first.id,
            row_key=f"row-{index}",
            identity_values={"id": index},
        )
        session.add(contribution)
        contributions.append(contribution)
    session.flush()
    return table, run, contributions


def _write(session: Session, run: TabularOntologyMaterializationRun, contributions) -> int:
    return write_tabular_entity_lineage_from_contributions(
        session,
        run=run,
        entity_type="person",
        emitter=EmitterEnvelope(tool_name="tabular_ontology.materialize"),
        contribution_ids=[contribution.id for contribution in contributions],
    )


def _edges(session: Session, table_id: uuid.UUID) -> list[AssetEdge]:
    return list(session.exec(select(AssetEdge).where(AssetEdge.upstream_id == table_id)).all())


def _pins(session: Session, edge_id: uuid.UUID) -> list[AssetEdgeSnapshot]:
    return list(
        session.exec(select(AssetEdgeSnapshot).where(AssetEdgeSnapshot.edge_id == edge_id)).all()
    )


def test_unchanged_row_across_snapshots_keeps_one_edge_and_pins_each(
    db_session: Session, project: Project, admin_user: User
) -> None:
    table, run, (contribution,) = _row_lineage(db_session, project, admin_user, rows=1)
    snapshots = [contribution.source_transaction_id]

    assert _write(db_session, run, [contribution]) == 2
    for _ in range(4):
        snapshot = _transaction(db_session, project, table.id)
        contribution.source_transaction_id = snapshot.id
        db_session.add(contribution)
        db_session.flush()
        snapshots.append(snapshot.id)
        assert _write(db_session, run, [contribution]) == 1
    assert _write(db_session, run, [contribution]) == 0

    (edge,) = _edges(db_session, table.id)
    assert edge.locator == {"row_key": "row-0", "identity": {"id": 0}}
    pins = _pins(db_session, edge.id)
    assert sorted(pin.transaction_id for pin in pins) == sorted(snapshots)
    assert {pin.materialization_run_id for pin in pins} == {run.id}
    assert all(
        pin.edge_metadata["source_transaction_id"] == str(pin.transaction_id) for pin in pins
    )


def _pinned_copy(
    session: Session, edge: AssetEdge, transaction_id: uuid.UUID, age_minutes: int
) -> uuid.UUID:
    """An edge written the old way: the snapshot pinned into its locator."""

    copy_id = uuid.uuid4()
    session.execute(
        text(
            """
            INSERT INTO asset_edges (
                id, created_at, updated_at, tenant_id, project_branch_id, upstream_kind,
                upstream_id, downstream_kind, downstream_id, edge_type, edge_metadata,
                locator, downstream_locator, emitter_kind, model_id, conversation_id, created_by
            )
            SELECT :copy, created_at - make_interval(mins => :age), updated_at, tenant_id,
                   project_branch_id, upstream_kind, upstream_id, downstream_kind,
                   downstream_id, edge_type,
                   edge_metadata || jsonb_build_object('source_transaction_id', CAST(:tx AS text)),
                   locator || jsonb_build_object('transaction_id', CAST(:tx AS text)),
                   downstream_locator, emitter_kind, model_id, conversation_id, created_by
            FROM asset_edges WHERE id = :id
            """
        ),
        {"copy": copy_id, "id": edge.id, "tx": transaction_id, "age": age_minutes},
    )
    return copy_id


def test_fold_keeps_one_edge_per_row_and_loses_nothing(
    db_session: Session, project: Project, admin_user: User
) -> None:
    table, run, contributions = _row_lineage(db_session, project, admin_user, rows=2)
    _write(db_session, run, contributions)
    unpinned, only_pinned = sorted(
        _edges(db_session, table.id), key=lambda edge: edge.downstream_id
    )
    row_b_locator = dict(only_pinned.locator)
    snapshots = [_transaction(db_session, project, table.id).id for _ in range(3)]
    # Row A: the current unpinned edge plus three legacy pinned twins.
    legacy = [
        _pinned_copy(db_session, unpinned, tx, age) for tx, age in zip(snapshots, (30, 20, 10))
    ]
    # Row B: only legacy pinned edges; the oldest becomes the row edge.
    db_session.execute(
        text("DELETE FROM asset_edge_snapshots WHERE edge_id = :id"), {"id": only_pinned.id}
    )
    oldest = _pinned_copy(db_session, only_pinned, snapshots[0], 50)
    newer = _pinned_copy(db_session, only_pinned, snapshots[1], 5)
    db_session.delete(only_pinned)
    db_session.flush()
    operation = ProvenanceOperation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        asset_kind="entity",
        asset_id=unpinned.downstream_id,
        operation_type="materialize",
        origin_class="deterministic_system",
    )
    db_session.add(operation)
    db_session.flush()
    unit = AssetUnitProvenance(
        tenant_id=project.tenant_id,
        project_id=project.id,
        asset_kind="entity",
        asset_id=unpinned.downstream_id,
        unit_key="name",
        locator={},
        origin_class="deterministic_system",
        operation_id=operation.id,
        edge_id=legacy[1],
    )
    correction = AssetEdgeCorrection(
        tenant_id=project.tenant_id, project_id=project.id, edge_id=newer
    )
    db_session.add_all([unit, correction])
    db_session.flush()

    preview = fold_tabular_lineage_snapshots(db_session, datatable_id=table.id, dry_run=True)
    assert (preview.pinned_edges, preview.edges_folded) == (5, 0)
    assert len(_edges(db_session, table.id)) == 6

    result = fold_tabular_lineage_snapshots(db_session, datatable_id=table.id, entities_per_batch=1)
    assert result.batches == 2
    assert result.edges_folded == 4
    assert result.edges_rewritten == 1
    assert result.pins_written == 5
    assert (result.provenance_repointed, result.corrections_repointed) == (1, 1)

    row_a, row_b = sorted(_edges(db_session, table.id), key=lambda edge: edge.downstream_id)
    assert row_a.id == unpinned.id
    assert row_b.id == oldest
    assert row_b.locator == row_b_locator
    assert "transaction_id" not in row_b_locator
    assert sorted(pin.transaction_id for pin in _pins(db_session, row_a.id)) == sorted(
        [contributions[0].source_transaction_id, *snapshots]
    )
    assert sorted(pin.transaction_id for pin in _pins(db_session, row_b.id)) == sorted(
        snapshots[:2]
    )
    folded = {pin.transaction_id: pin for pin in _pins(db_session, row_a.id)}[snapshots[1]]
    assert folded.edge_metadata["source_transaction_id"] == str(snapshots[1])
    assert folded.materialization_run_id == run.id
    assert folded.created_at < unpinned.created_at - timedelta(minutes=19)
    db_session.refresh(unit)
    db_session.refresh(correction)
    assert (unit.edge_id, correction.edge_id) == (row_a.id, row_b.id)

    again = fold_tabular_lineage_snapshots(db_session, datatable_id=table.id)
    assert (again.pinned_edges, again.batches, again.pins_written) == (0, 0, 0)


def test_trace_locator_matches_a_snapshot_through_its_pin_or_legacy_locator(
    db_session: Session, project: Project, admin_user: User
) -> None:
    table, run, (contribution,) = _row_lineage(db_session, project, admin_user, rows=1)
    _write(db_session, run, [contribution])
    (edge,) = _edges(db_session, table.id)
    other = _transaction(db_session, project, table.id).id
    legacy = db_session.get(AssetEdge, _pinned_copy(db_session, edge, other, age_minutes=1))
    pins = _snapshot_pins(db_session, [edge, legacy])
    pinned = str(contribution.source_transaction_id)
    asked = {"row_key": "row-0", "transaction_id": pinned}

    def matches(candidate: AssetEdge, locator: dict) -> bool:
        return _edge_matches_origin_locator(
            candidate,
            LineageDirection.DOWNSTREAM,
            locator,
            TraceLocatorRole.SOURCE,
            pins.get(candidate.id, frozenset()),
        )

    assert matches(edge, asked)
    assert not matches(edge, {**asked, "transaction_id": str(other)})
    assert not matches(edge, {**asked, "row_key": "row-9"})
    assert matches(legacy, {**asked, "transaction_id": str(other)})
    assert not matches(legacy, asked)
