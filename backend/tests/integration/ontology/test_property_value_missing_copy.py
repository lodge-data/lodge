"""Missing typed values use COPY without weakening reconciliation transactions."""

from __future__ import annotations

import uuid

import pytest
from psycopg2.errors import ForeignKeyViolation
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values import bulk_writes, entity_bulk
from backend.modules.ontology.property_values.bulk_writes import _VALUE_COLUMNS
from backend.modules.ontology.property_values.write_metrics import PropertyWriteMetrics
from backend.tests.unit.ontology.test_property_value_bulk_sync import (
    _definitions,
    _entity,
    _typed_rows,
)

pytestmark = pytest.mark.integration


def _sync(session: Session, project: Project, ids: list[uuid.UUID], **kwargs) -> int:
    return entity_bulk.sync_existing_entity_property_values(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_ids=ids, **kwargs
    )


def _physical(session: Session, entity_id: uuid.UUID) -> dict[str, tuple]:
    return {
        row[0]: tuple(row[1:])
        for row in session.execute(
            text(
                "SELECT property_name, id, ctid::text, updated_at FROM ontology_property_values "
                "WHERE entity_id=:id ORDER BY property_name"
            ),
            {"id": entity_id},
        )
    }


def test_actual_sync_separates_inserts_updates_deletes_and_unchanged(
    db_session: Session, project: Project
) -> None:
    _definitions(db_session, project)
    entity = _entity(
        db_session, project, {"capacity": "1", "tier": "Gold", "commissioned": "2021-03-04"}
    )
    assert _sync(db_session, project, [entity.id]) == 3
    db_session.commit()
    before = _physical(db_session, entity.id)
    entity.properties = {"capacity": "2", "active": "yes", "commissioned": "2021-03-04"}
    db_session.add(entity)
    db_session.commit()
    progress = []
    metrics = PropertyWriteMetrics()
    with metrics.capture():
        assert (
            _sync(
                db_session,
                project,
                [entity.id],
                chunk_callback=lambda *value: progress.append(value),
            )
            == 3
        )
        assert metrics.payload()["insert_parsed"]["statement_rows"] == 1
        assert metrics.payload()["upsert"]["statement_rows"] == 1
        assert metrics.payload()["delete"]["statement_rows"] == 1
        assert all(not value.get("committed_rows") for value in metrics.payload().values())
        db_session.commit()
        metrics.committed()
    assert progress == [(0, 1), (1, 1)]
    assert metrics.payload()["insert_parsed"]["committed_rows"] == 1
    after = _physical(db_session, entity.id)
    assert after["commissioned"] == before["commissioned"]
    assert after["capacity"][0] == before["capacity"][0]
    assert after["capacity"][1] != before["capacity"][1]
    assert set(after) == {"capacity", "active", "commissioned"}
    assert float(_typed_rows(db_session, entity.id)["capacity"][3]) == 2
    assert _typed_rows(db_session, entity.id)["active"][4] is True
    with metrics.capture():
        assert _sync(db_session, project, [entity.id]) == 0
        db_session.commit()
        metrics.committed()
    assert _physical(db_session, entity.id) == after
    assert metrics.payload()["insert_parsed"]["calls"] == 1
    assert metrics.payload()["upsert"]["calls"] == 1


def test_concurrent_insert_falls_back_and_preserves_outer_transaction(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _definitions(db_session, project)
    entity = _entity(db_session, project, {"capacity": "42", "active": "yes"})
    original = entity_bulk.insert_missing_property_values
    raced = []

    def insert_after_read(session, *, values):
        if values and not raced:
            rival_value = dict(values[0])
            rival_value.update(id=uuid.uuid4(), raw_text="999", value_text="999", value_number=999)
            with Session(session.get_bind()) as rival, PropertyWriteMetrics().capture():
                bulk_writes.upsert_property_values(rival, values=[rival_value])
                rival.commit()
            raced.append(rival_value["id"])
        original(session, values=values)

    monkeypatch.setattr(entity_bulk, "insert_missing_property_values", insert_after_read)
    # This work predates the COPY savepoint and must survive its conflict rollback.
    db_session.execute(
        text("UPDATE entities SET canonical_name='outer transaction retained' WHERE id=:id"),
        {"id": entity.id},
    )
    metrics = PropertyWriteMetrics()
    with metrics.capture():
        assert _sync(db_session, project, [entity.id]) == 2
        db_session.commit()
        metrics.committed()
    assert len(raced) == 1
    rows = _typed_rows(db_session, entity.id)
    assert rows["capacity"][1] == "42"
    assert rows["active"][1] == "yes"
    assert (
        db_session.execute(
            text("SELECT canonical_name FROM entities WHERE id=:id"), {"id": entity.id}
        ).scalar_one()
        == "outer transaction retained"
    )
    assert metrics.payload()["insert_parsed"]["failed_calls"] == 1
    assert metrics.payload()["insert_parsed"]["statement_rows"] == 0
    assert metrics.payload()["upsert"]["committed_rows"] == 2
    assert _sync(db_session, project, [entity.id]) == 0


@pytest.mark.parametrize("wrapped", [False, True])
def test_non_unique_copy_error_propagates_without_upsert_fallback(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wrapped: bool
) -> None:
    _definitions(db_session, project)
    entity = _entity(db_session, project, {"capacity": "42"})
    _sync(db_session, project, [entity.id])
    db_session.commit()
    row = db_session.exec(
        select(OntologyPropertyValue).where(col(OntologyPropertyValue.entity_id) == entity.id)
    ).one()
    value = {column: getattr(row, column) for column in _VALUE_COLUMNS}
    value.update(id=uuid.uuid4(), project_branch_id=uuid.uuid4())

    def unexpected_fallback(*args, **kwargs):
        pytest.fail("A foreign-key violation must not be treated as an insert race")

    monkeypatch.setattr(bulk_writes, "upsert_property_values", unexpected_fallback)
    if wrapped:
        original = bulk_writes.copy_insert_text_rows

        def sqlalchemy_error(*args, **kwargs):
            try:
                return original(*args, **kwargs)
            except ForeignKeyViolation as exc:
                raise IntegrityError("COPY", {}, exc) from exc

        monkeypatch.setattr(bulk_writes, "copy_insert_text_rows", sqlalchemy_error)
    with pytest.raises(IntegrityError if wrapped else ForeignKeyViolation):
        bulk_writes.insert_missing_property_values(db_session, values=[value])
    assert db_session.execute(text("SELECT 1")).scalar_one() == 1
    assert _typed_rows(db_session, entity.id)["capacity"][1] == "42"


def test_partial_committed_page_retry_only_writes_missing_values(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _definitions(db_session, project)
    entities = [
        _entity(db_session, project, {"capacity": str(i), "active": "yes"}) for i in range(3)
    ]
    ids = [entity.id for entity in entities]
    assert _sync(db_session, project, ids[:1]) == 2
    db_session.commit()
    retained = _physical(db_session, ids[0])
    original = bulk_writes.copy_insert_text_rows

    def fail_after_copy(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("lost page before commit")

    monkeypatch.setattr(bulk_writes, "copy_insert_text_rows", fail_after_copy)
    metrics = PropertyWriteMetrics()
    with pytest.raises(RuntimeError, match="lost page"):
        with metrics.capture():
            _sync(db_session, project, ids[1:])
    db_session.rollback()
    assert metrics.payload()["insert_parsed"]["statement_rows"] == 0
    assert not metrics.payload()["insert_parsed"].get("committed_rows")
    assert _typed_rows(db_session, ids[1]) == {}
    monkeypatch.setattr(bulk_writes, "copy_insert_text_rows", original)
    assert _sync(db_session, project, ids) == 4
    db_session.commit()
    assert _physical(db_session, ids[0]) == retained
    assert all(len(_typed_rows(db_session, row_id)) == 2 for row_id in ids)
    assert _sync(db_session, project, ids) == 0


def test_cancellation_after_copy_rolls_back_and_publishes_no_committed_rows(
    db_session: Session, project: Project
) -> None:
    _definitions(db_session, project)
    entity = _entity(db_session, project, {"capacity": "42", "active": "yes"})
    metrics = PropertyWriteMetrics()

    def cancel_after_chunk(done, total):
        if done:
            raise RuntimeError("cancel requested")

    with pytest.raises(RuntimeError, match="cancel requested"):
        with metrics.capture():
            _sync(db_session, project, [entity.id], chunk_callback=cancel_after_chunk)
    db_session.rollback()
    assert metrics.payload()["insert_parsed"]["statement_rows"] == 2
    assert not metrics.payload()["insert_parsed"].get("committed_rows")
    assert _typed_rows(db_session, entity.id) == {}


def test_definition_change_and_retirement_reconcile_existing_row(
    db_session: Session, project: Project
) -> None:
    from backend.models.base import utcnow
    from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition

    _definitions(db_session, project)
    entity = _entity(db_session, project, {"capacity": "1"})
    assert _sync(db_session, project, [entity.id]) == 1
    db_session.commit()
    before = _physical(db_session, entity.id)["capacity"]
    definition = db_session.exec(
        select(OntologyPropertyDefinition).where(
            col(OntologyPropertyDefinition.project_id) == project.id,
            col(OntologyPropertyDefinition.name) == "capacity",
        )
    ).one()
    definition.value_type = "enum"
    definition.enum_values = ["one"]
    definition.value_aliases = {"1": "one"}
    db_session.add(definition)
    db_session.commit()
    assert _sync(db_session, project, [entity.id]) == 1
    db_session.commit()
    assert _physical(db_session, entity.id)["capacity"][0] == before[0]
    row = _typed_rows(db_session, entity.id)["capacity"]
    assert row[:4] == ("enum", "1", "one", None)
    definition.deprecated_at = utcnow()
    db_session.add(definition)
    db_session.commit()
    assert _sync(db_session, project, [entity.id]) == 1
    db_session.commit()
    assert _typed_rows(db_session, entity.id) == {}


@pytest.mark.parametrize(
    "raw", [0.1, -3.141592653589793, 1.23456789e20, "0.10000000000000001", "unparsed"]
)
def test_fractional_numeric_retry_does_not_stage_false_changes(
    db_session: Session, project: Project, raw
) -> None:
    _definitions(db_session, project)
    entity = _entity(db_session, project, {"capacity": raw})
    assert _sync(db_session, project, [entity.id]) == 1
    db_session.commit()
    before = _physical(db_session, entity.id)
    metrics = PropertyWriteMetrics()
    with metrics.capture():
        assert _sync(db_session, project, [entity.id]) == 0
        db_session.commit()
        metrics.committed()
    assert _physical(db_session, entity.id) == before
    assert not ({"stage_copy", "upsert", "insert_parsed", "delete"} & metrics.payload().keys())
    # Equal display text is not enough: a corrupted numeric column must still
    # be repaired rather than hidden by the no-op comparison.
    db_session.execute(
        text("UPDATE ontology_property_values SET value_number=42 WHERE entity_id=:id"),
        {"id": entity.id},
    )
    db_session.commit()
    assert _sync(db_session, project, [entity.id]) == 1
    db_session.commit()
    assert _sync(db_session, project, [entity.id]) == 0


@pytest.mark.parametrize(
    "raw",
    [
        "1e3",
        "-2E-3",
        ".5",
        "-.5",
        " 0.1 ",
        "\t12.5\t",
        "12.5\n",
        "1" * 33,
        "1.2345678901234567",
        "9007199254740993",
    ],
)
def test_new_numeric_lane_matches_canonical_parser(
    db_session: Session, project: Project, raw: str
) -> None:
    from backend.modules.ontology.property_values.service import (
        sync_property_values_for_new_entity_ids,
    )

    _definitions(db_session, project)
    reference = _entity(db_session, project, {"capacity": raw})
    candidate = _entity(db_session, project, {"capacity": raw})
    assert _sync(db_session, project, [reference.id]) == 1
    assert (
        sync_property_values_for_new_entity_ids(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_ids=[candidate.id],
        )
        == 1
    )
    db_session.commit()
    assert _typed_rows(db_session, candidate.id) == _typed_rows(db_session, reference.id)
