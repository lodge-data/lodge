"""Typed-index recovery preserves entities and obeys explicit page/write bounds."""

import uuid
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.ontology.property_values import entity_bulk

pytestmark = pytest.mark.integration


def seed(session, project):
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Preserved record",
        properties={"score": 0.123456789012345, "label": "Preserved"},
        valid_from=datetime(2001, 1, 1, tzinfo=timezone.utc),
    )
    session.add(entity)
    for name, kind in [("score", "number"), ("label", "string")]:
        session.add(
            OntologyPropertyDefinition(
                project_id=project.id,
                tenant_id=project.tenant_id,
                name=name,
                value_type=kind,
            )
        )
    session.flush()
    entity_bulk.sync_existing_entity_property_values(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[entity.id],
    )
    session.commit()
    row = session.exec(
        select(OntologyPropertyValue).where(
            OntologyPropertyValue.entity_id == entity.id,
            OntologyPropertyValue.property_name == "score",
        )
    ).one()
    row.value_number = Decimal("0.1234567890123")
    row.raw_text = row.value_text = "0.1234567890123"
    session.add(row)
    session.commit()
    return entity, row


def repair(session, project, entity, **kwargs):
    return entity_bulk.sync_existing_entity_property_values(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[entity.id],
        chunk_callback=lambda *_: None,
        repair_limits=entity_bulk.PropertyIndexRepairLimits(),
        **kwargs,
    )


def test_index_only_repair_preserves_entity_and_unchanged_rows(db_session, project, monkeypatch):
    entity, score = seed(db_session, project)
    # Resolution-merged archival is legitimate existing output, not a reason to
    # change the record or silently exclude its derived values from coverage.
    entity.archived_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db_session.add(entity)
    db_session.commit()
    before_entity = db_session.execute(
        text("SELECT to_jsonb(e) FROM entities e WHERE id=:id"), {"id": entity.id}
    ).scalar_one()
    physical = text(
        "SELECT property_name,ctid::text,updated_at FROM ontology_property_values "
        "WHERE entity_id=:id ORDER BY property_name"
    )
    before_values = db_session.execute(physical, {"id": entity.id}).all()

    def forbidden(*args, **kwargs):
        raise AssertionError("Index recovery must not inspect or write geo/time bindings")

    for name in (
        "geo_bindings_for_project",
        "time_bindings_for_project",
        "sync_geo_positions_for_entities",
        "sync_entity_valid_windows",
    ):
        monkeypatch.setattr(entity_bulk, name, forbidden)
    assert repair(db_session, project, entity) == 1
    db_session.commit()
    db_session.refresh(score)
    assert score.value_number == Decimal(str(entity.properties["score"]))
    after_entity = db_session.execute(
        text("SELECT to_jsonb(e) FROM entities e WHERE id=:id"), {"id": entity.id}
    ).scalar_one()
    assert after_entity == before_entity
    after_values = db_session.execute(physical, {"id": entity.id}).all()
    assert before_values[0] == after_values[0]  # Unchanged label is physically untouched.
    assert repair(db_session, project, entity) == 0
    db_session.commit()
    assert db_session.execute(physical, {"id": entity.id}).all() == after_values


@pytest.mark.parametrize(
    "damage", ["writes", "values", "entities", "duplicate", "missing", "scope", "cancel"]
)
def test_index_repair_rejects_overruns_and_preserves_existing_values(db_session, project, damage):
    entity, score = seed(db_session, project)
    limits = entity_bulk.PropertyIndexRepairLimits()
    ids = [entity.id]
    tenant = project.tenant_id

    def callback(*_):
        return None

    if damage == "writes":
        limits = replace(limits, changes=0)
    elif damage == "values":
        limits = replace(limits, values=1)
    elif damage == "entities":
        limits = replace(limits, entities=1)
        ids.append(uuid.uuid4())
    elif damage == "duplicate":
        ids.append(entity.id)
    elif damage == "missing":
        ids = [uuid.uuid4()]
    elif damage == "scope":
        tenant = uuid.uuid4()
    else:

        def callback(*_):
            raise ValueError("cancelled")

    with pytest.raises(ValueError):
        entity_bulk.sync_existing_entity_property_values(
            db_session,
            project_id=project.id,
            tenant_id=tenant,
            entity_ids=ids,
            chunk_callback=callback,
            repair_limits=limits,
        )
    db_session.rollback()
    db_session.refresh(score)
    assert score.value_number == Decimal("0.1234567890123")


def test_index_repair_reads_current_entity_properties(db_session, project):
    entity, score = seed(db_session, project)
    original = dict(entity.properties)
    with Session(db_session.get_bind()) as other:
        current = other.get(Entity, entity.id)
        current.properties = {**current.properties, "score": 9.75}
        other.add(current)
        other.commit()
    assert entity.properties == original
    assert repair(db_session, project, entity) == 1
    db_session.commit()
    db_session.refresh(entity)
    db_session.refresh(score)
    assert entity.properties["score"] == 9.75
    assert score.value_number == Decimal("9.75")


@pytest.mark.parametrize("merged", [False, True])
def test_index_repair_respects_main_membership_for_scalar_rows(db_session, project, merged):
    from backend.tests.integration.branches.test_main_compaction_triggers import _branch, _join_main

    entity, score = seed(db_session, project)
    entity_id, score_id = entity.id, score.id
    branch = _branch(db_session, project)
    db_session.execute(
        text("UPDATE entities SET project_branch_id=:branch WHERE id=:id"),
        {"branch": branch.id, "id": entity.id},
    )
    db_session.execute(
        text("UPDATE ontology_property_values SET project_branch_id=:branch WHERE entity_id=:id"),
        {"branch": branch.id, "id": entity.id},
    )
    db_session.commit()
    if merged:
        _join_main(db_session, project, branch)
        assert repair(db_session, project, entity) == 1
        db_session.commit()
        db_session.refresh(score)
        assert score.value_number == Decimal(str(entity.properties["score"]))
        assert repair(db_session, project, entity) == 0
    else:
        from types import SimpleNamespace

        with pytest.raises(ValueError, match="scope"):
            repair(db_session, project, SimpleNamespace(id=entity_id))
        db_session.rollback()
        assert db_session.execute(
            text("SELECT value_number FROM ontology_property_values WHERE id=:id"),
            {"id": score_id},
        ).scalar_one() == Decimal("0.1234567890123")
