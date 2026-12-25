"""Wide typed-index pages shrink without raising limits or losing checkpoint coverage."""

from dataclasses import replace

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.ontology.property_values import entity_bulk
from backend.modules.ontology.tabular_mapping.bounded_property_index import (
    reconcile_bounded_index_page,
)
from backend.tests.integration.ontology.test_bounded_property_index_worker import seed
from backend.tests.unit.tabular.test_tabular_property_index_runs import _Lease
from backend.workers import tabular_property_index as worker

pytestmark = pytest.mark.integration


def wide_fixture(session, session_factory, project, monkeypatch, width):
    for ordinal in range(width):
        session.add(
            OntologyPropertyDefinition(
                project_id=project.id,
                tenant_id=project.tenant_id,
                name=f"value_{ordinal}",
                value_type="number",
            )
        )
    session.commit()
    parent, child, claim = seed(
        session,
        session_factory,
        project,
        monkeypatch,
        max_changes=10_000,
    )
    entities = list(session.exec(select(Entity).where(Entity.project_id == project.id)))
    assert len(entities) == 2
    for entity in entities:
        entity.properties = {**entity.properties, **{f"value_{n}": n for n in range(width)}}
        session.add(entity)
    session.commit()
    return parent, child, claim, entities


def run_worker(child, claim):
    worker.execute_property_index_run(
        run_id=child.id,
        lease=_Lease(),
        lease_token=claim.lease_token,
    )


def test_worker_shrinks_change_page_and_covers_every_entity(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    parent, child, claim, entities = wide_fixture(
        db_session,
        session_factory,
        project,
        monkeypatch,
        1_100,
    )
    before = db_session.execute(
        text("SELECT id,to_jsonb(e) FROM entities e WHERE project_id=:project ORDER BY id"),
        {"project": project.id},
    ).all()
    run_worker(child, claim)
    db_session.expire_all()
    assert child.status == "completed" and child.rows_processed == child.rows_total == 2
    progress = parent.execution_options["bounded_recovery"]["property_index"]["progress"]
    assert progress["rows"] == 2 and progress["changes"] == 2_202
    assert progress["cursor"] == str(max(entity.id for entity in entities))
    assert progress["page_entities"] == 1
    assert parent.execution_options["bounded_recovery"]["property_index"]["max_changes"] == 10_000
    assert len(db_session.exec(select(OntologyPropertyValue)).all()) == 2_202
    assert child.telemetry["items"]["index_typed_property_values"] == 2
    assert child.telemetry["attempted_items"]["index_typed_property_values"] == 3
    assert (
        db_session.execute(
            text("SELECT id,to_jsonb(e) FROM entities e WHERE project_id=:project ORDER BY id"),
            {"project": project.id},
        ).all()
        == before
    )


def small_value_cap(monkeypatch, limit):
    original = entity_bulk.PropertyIndexRepairLimits
    monkeypatch.setattr(
        entity_bulk,
        "PropertyIndexRepairLimits",
        lambda **kwargs: replace(
            original(**kwargs),
            values=limit,
        ),
    )


def test_existing_value_overrun_reuses_smaller_page_without_rewriting_values(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    parent, child, claim, entities = wide_fixture(
        db_session,
        session_factory,
        project,
        monkeypatch,
        8,
    )
    entity_bulk.sync_existing_entity_property_values(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[entity.id for entity in entities],
    )
    db_session.commit()
    physical = text("SELECT id,ctid::text,updated_at FROM ontology_property_values ORDER BY id")
    before = db_session.execute(physical).all()
    small_value_cap(monkeypatch, 10)
    run_worker(child, claim)
    db_session.expire_all()
    assert child.status == "completed" and child.rows_processed == 2
    progress = parent.execution_options["bounded_recovery"]["property_index"]["progress"]
    assert progress["page_entities"] == 1 and progress["changes"] == 0
    assert db_session.execute(physical).all() == before


def test_single_wide_record_still_fails_before_any_write(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    _, child, claim, _ = wide_fixture(db_session, session_factory, project, monkeypatch, 11)
    small_value_cap(monkeypatch, 10)
    with pytest.raises(entity_bulk.IndexRepairPageLimitExceeded, match="page bound"):
        run_worker(child, claim)
    db_session.expire_all()
    assert child.rows_processed == 0
    assert db_session.exec(select(OntologyPropertyValue)).all() == []


def test_shrinking_page_checks_cancellation_before_retry_writes(
    db_session,
    session_factory,
    project,
    monkeypatch,
):
    parent, child, _, entities = wide_fixture(
        db_session,
        session_factory,
        project,
        monkeypatch,
        1_100,
    )
    checks = 0

    def cancel():
        nonlocal checks
        checks += 1
        if checks == 2:
            raise ValueError("cancelled during page reduction")

    with pytest.raises(ValueError, match="cancelled"):
        reconcile_bounded_index_page(
            db_session,
            parent=parent,
            run=child,
            entity_ids=sorted(entity.id for entity in entities),
            check_cancel=cancel,
        )
    db_session.rollback()
    assert checks == 2
    assert db_session.exec(select(OntologyPropertyValue)).all() == []


@pytest.mark.parametrize("size", [0, -1, 129, True, "1"])
def test_invalid_saved_page_size_cannot_skip_or_expand_work(
    db_session,
    session_factory,
    project,
    monkeypatch,
    size,
):
    parent, child, claim = seed(db_session, session_factory, project, monkeypatch)
    recovery = parent.execution_options["bounded_recovery"]
    parent.execution_options = {
        **parent.execution_options,
        "bounded_recovery": {
            **recovery,
            "property_index": {
                **recovery["property_index"],
                "progress": {"page_entities": size, "generation": str(child.scratch_generation)},
            },
        },
    }
    db_session.add(parent)
    db_session.commit()
    with pytest.raises(ValueError, match="checkpoint"):
        run_worker(child, claim)
    db_session.expire_all()
    assert child.rows_processed == 0
    assert db_session.exec(select(OntologyPropertyValue)).all() == []
