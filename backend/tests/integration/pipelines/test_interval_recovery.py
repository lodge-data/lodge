"""Bounded relationship edits preserve before-images across worker checkpoints."""

import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization import interval_recovery as recovery
from tests.unit.tabular.test_async_materialization import _fixture

pytestmark = pytest.mark.integration


def seed(session, project, count=1):
    mapping, table = _fixture(session, project)
    tx = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="test/intervals.parquet",
        committed_at=utcnow(),
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(tx)
    session.flush()
    table.live_transaction_id = tx.id
    entities = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=f"Fixture {n}",
        )
        for n in range(count + 1)
    ]
    session.add_all([table, *entities])
    session.flush()
    edges = [
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=entities[0].id,
            to_entity_id=target.id,
            relationship_type="played_for",
            properties={"_tabular": {"mapping_id": str(mapping.id)}},
            valid_from=datetime(2017, 1, 1, tzinfo=timezone.utc),
            valid_to=datetime(2019, 1, 1, tzinfo=timezone.utc),
        )
        for target in entities[1:]
    ]
    run = TabularOntologyMaterializationRun(
        mapping_id=mapping.id,
        datatable_id=table.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_transaction_id=tx.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
        lease_token=uuid.uuid4(),
        execution_options={"bounded_recovery": {"version": 1}},
    )
    session.add_all([run, *edges])
    session.commit()
    changes = [
        recovery.VerifiedIntervalRepair(
            relationship_id=edge.id,
            from_entity_id=edge.from_entity_id,
            to_entity_id=edge.to_entity_id,
            relationship_type=edge.relationship_type,
            expected_updated_at=edge.updated_at.replace(tzinfo=timezone.utc),
            valid_from=datetime(2015, 1, 1, tzinfo=timezone.utc),
            valid_to=edge.valid_to,
        )
        for edge in edges
    ]
    return dict(
        run=run,
        mapping=mapping,
        table=table,
        changes=changes,
        mapping_fingerprint=mapping_content_fingerprint(mapping),
        phase_checkpoint=session.commit,
    ), edges


def test_interval_recovery_preserves_before_images_and_resumes(db_session, project, monkeypatch):
    args, edges = seed(db_session, project, count=2)
    monkeypatch.setattr(recovery, "_BATCH", 1)
    calls = 0

    def interrupted():
        nonlocal calls
        db_session.commit()
        calls += 1
        if calls == 2:
            raise RuntimeError("worker stopped after committed batch")

    args["phase_checkpoint"] = interrupted
    with pytest.raises(RuntimeError, match="worker stopped"):
        recovery.apply_verified_interval_repairs(db_session, **args)
    db_session.rollback()
    db_session.refresh(args["run"])
    checkpoint = args["run"].execution_options["bounded_recovery"]["interval_repair"]
    assert len(checkpoint["backups"]) == 1
    assert len(checkpoint["changes"]) == 2
    # A fresh source verifier returns only dates still needing correction.
    args["changes"] = [
        change
        for change in args["changes"]
        if str(change.relationship_id) not in checkpoint["backups"]
    ]
    args["phase_checkpoint"] = db_session.commit
    assert recovery.apply_verified_interval_repairs(db_session, **args) == 2
    args["changes"] = []
    assert recovery.apply_verified_interval_repairs(db_session, **args) == 2
    backups = args["run"].execution_options["bounded_recovery"]["interval_repair"]["backups"]
    assert len(backups) == 2
    for edge in edges:
        db_session.refresh(edge)
        assert edge.valid_from.year == 2015
        assert backups[str(edge.id)]["before"]["valid_from"].startswith("2017-")
    assert args["run"].status == "running"


@pytest.mark.parametrize(
    "damage", ["revision", "mapping", "source", "ownership", "narrowing", "endpoint"]
)
def test_interval_recovery_rejects_unverified_changes(db_session, project, damage):
    args, (edge,) = seed(db_session, project)
    if damage == "revision":
        edge.updated_at = utcnow() + timedelta(seconds=1)
        db_session.add(edge)
    elif damage == "mapping":
        args["mapping"].mapping_config = {"entity_type": "other"}
        db_session.add(args["mapping"])
    elif damage == "source":
        args["table"].live_transaction_id = None
        db_session.add(args["table"])
    elif damage == "ownership":
        edge.properties = {"_tabular": {"mapping_id": str(uuid.uuid4())}}
        db_session.add(edge)
    elif damage == "narrowing":
        args["changes"] = [
            replace(args["changes"][0], valid_from=datetime(2018, 1, 1, tzinfo=timezone.utc))
        ]
    else:
        args["changes"] = [replace(args["changes"][0], to_entity_id=uuid.uuid4())]
    db_session.commit()
    with pytest.raises(ValueError):
        recovery.apply_verified_interval_repairs(db_session, **args)
    db_session.rollback()
    db_session.refresh(edge)
    assert edge.valid_from.year == 2017
    assert "interval_repair" not in args["run"].execution_options["bounded_recovery"]


def test_interval_recovery_preserves_changes_after_checkpoint(db_session, project):
    args, (edge,) = seed(db_session, project)
    recovery.apply_verified_interval_repairs(db_session, **args)
    original = dict(args["run"].execution_options["bounded_recovery"]["interval_repair"]["backups"])
    edge.valid_to += timedelta(days=1)
    db_session.add(edge)
    db_session.commit()
    with pytest.raises(ValueError, match="changed after its checkpoint"):
        recovery.apply_verified_interval_repairs(db_session, **args)
    db_session.rollback()
    db_session.refresh(edge)
    assert edge.valid_to.day == 2
    assert (
        args["run"].execution_options["bounded_recovery"]["interval_repair"]["backups"] == original
    )


@pytest.mark.parametrize("damage", ["duplicate", "over_budget", "naive", "cancel"])
def test_interval_recovery_bounds_and_cancellation(db_session, project, damage):
    args, (edge,) = seed(db_session, project)
    change = args["changes"][0]
    if damage == "duplicate":
        args["changes"] = [change, change]
    elif damage == "over_budget":
        args["changes"] = [replace(change, relationship_id=uuid.uuid4()) for _ in range(1001)]
    elif damage == "naive":
        args["changes"] = [replace(change, valid_from=change.valid_from.replace(tzinfo=None))]
    else:

        def cancelled():
            raise ValueError("worker cancelled")

        args["phase_checkpoint"] = cancelled
    with pytest.raises(ValueError):
        recovery.apply_verified_interval_repairs(db_session, **args)
    db_session.rollback()
    db_session.refresh(edge)
    assert edge.valid_from.year == 2017


@pytest.mark.parametrize("damage", ["omit_pending", "new_date", "tampered_plan", "new_mapping"])
def test_interval_retry_rejects_changed_or_missing_work(db_session, project, monkeypatch, damage):
    args, edges = seed(db_session, project, count=2)
    monkeypatch.setattr(recovery, "_BATCH", 1)
    calls = 0

    def interrupted():
        nonlocal calls
        db_session.commit()
        calls += 1
        if calls == 2:
            raise RuntimeError("interrupted")

    args["phase_checkpoint"] = interrupted
    with pytest.raises(RuntimeError):
        recovery.apply_verified_interval_repairs(db_session, **args)
    db_session.rollback()
    db_session.refresh(args["run"])
    args["phase_checkpoint"] = db_session.commit
    if damage == "omit_pending":
        args["changes"] = []
    elif damage == "new_date":
        args["changes"] = [
            replace(c, valid_from=c.valid_from - timedelta(days=1)) for c in args["changes"]
        ]
    elif damage == "new_mapping":
        args["mapping"].mapping_config = {
            **args["mapping"].mapping_config,
            "name_column": "changed",
        }
        db_session.add(args["mapping"])
        db_session.commit()
        args["mapping_fingerprint"] = mapping_content_fingerprint(args["mapping"])
    else:
        import copy

        options = copy.deepcopy(args["run"].execution_options)
        options["bounded_recovery"]["interval_repair"]["changes"][0]["valid_from"] = (
            "2014-01-01T00:00:00+00:00"
        )
        args["run"].execution_options = options
        db_session.add(args["run"])
        db_session.commit()
    with pytest.raises(ValueError):
        recovery.apply_verified_interval_repairs(db_session, **args)
    db_session.rollback()
    for edge in edges:
        db_session.refresh(edge)
    assert sorted(edge.valid_from.year for edge in edges) == [2015, 2017]


def test_interval_writer_reads_locked_database_revision(db_session, project):
    args, (edge,) = seed(db_session, project)
    # Keep the original row resident, just as the source verifier does.
    original_revision = edge.updated_at
    with Session(db_session.get_bind()) as other:
        current = other.get(EntityRelationship, edge.id)
        current.valid_to = datetime(2020, 1, 1, tzinfo=timezone.utc)
        current.updated_at = utcnow() + timedelta(seconds=1)
        other.add(current)
        other.commit()
    assert edge.updated_at == original_revision
    # Production checkpoints deliberately retain resident ORM instances.
    previous = db_session.expire_on_commit
    db_session.expire_on_commit = False
    try:
        with pytest.raises(ValueError, match="revision changed"):
            recovery.apply_verified_interval_repairs(db_session, **args)
    finally:
        db_session.expire_on_commit = previous
        db_session.rollback()
    db_session.refresh(edge)
    assert edge.valid_from.year == 2017 and edge.valid_to.year == 2020


def test_interval_recovery_rejects_foreign_execution_branch(db_session, project, monkeypatch):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.tests.support.main_membership import create_branch

    args, (edge,) = seed(db_session, project)
    branch = create_branch(db_session, project, "Foreign recovery execution")
    db_session.commit()
    monkeypatch.setattr(db_session, "expire_on_commit", False)
    db_session.refresh(args["run"])
    db_session.refresh(args["mapping"])
    with selected_branch_scope(branch.id):
        with pytest.raises(ValueError, match="execution branch"):
            recovery.apply_verified_interval_repairs(db_session, **args)
        db_session.rollback()
    db_session.refresh(edge)
    assert edge.valid_from.year == 2017
    assert "interval_repair" not in args["run"].execution_options["bounded_recovery"]


def test_interval_recovery_preserves_merged_relationship_identity(db_session, project):
    from sqlalchemy import text

    from backend.tests.support.main_membership import create_branch, join_main

    args, (edge,) = seed(db_session, project)
    edge_id = edge.id
    branch = create_branch(db_session, project, "Retained relationship output")
    join_main(db_session, project, branch)
    db_session.execute(
        text("UPDATE entity_relationships SET project_branch_id=:branch WHERE id=:id"),
        {"branch": branch.id, "id": edge_id},
    )
    db_session.commit()
    assert recovery.apply_verified_interval_repairs(db_session, **args) == 1
    db_session.commit()
    db_session.refresh(edge)
    assert edge.id == edge_id and edge.project_branch_id == branch.id
    assert edge.valid_from.year == 2015
    repair = args["run"].execution_options["bounded_recovery"]["interval_repair"]
    assert str(edge_id) in repair["backups"]
