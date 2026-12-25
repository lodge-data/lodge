"""PostgreSQL contracts for reusable tabular existing-entity staging."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.materialization import existing_entity_updates
from backend.modules.ontology.tabular_mapping.materialization.entities import tabular_entity_value

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("incoming_names", [None, ["rate"], ["rate", "count"], []])
def test_bulk_update_preserves_temporal_names_and_rerun_is_unchanged(
    db_session: Session,
    project: Project,
    incoming_names: list[str] | None,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Measured account",
        properties={
            "_tabular": {"mapping_id": "previous", "time_series_properties": ["count"]},
            "count": 12,
            "settings": {"old": True},
        },
    )
    db_session.add(entity)
    db_session.commit()
    metadata: dict[str, object] = {"mapping_id": "next", "source_transaction_id": "first"}
    if incoming_names is not None:
        metadata["time_series_properties"] = incoming_names
    values = tabular_entity_value(entity)
    values["properties"] = {"_tabular": metadata, "settings": {"new": True}, "rate": 0.5}
    changed = existing_entity_updates.persist_existing_tabular_entity_updates(
        db_session,
        values=[values],
    )
    db_session.commit()
    db_session.refresh(entity)
    assert changed == {entity.id}
    assert set(entity.properties["_tabular"]["time_series_properties"]) == {
        "count",
        *(incoming_names or []),
    }
    assert entity.properties["_tabular"]["mapping_id"] == "next"
    assert entity.properties["count"] == 12
    assert entity.properties["settings"] == {"new": True}
    metadata["source_transaction_id"] = "second"
    rerun = existing_entity_updates.persist_existing_tabular_entity_updates(
        db_session,
        values=[values],
    )
    assert rerun == set()


def test_scratch_tables_survive_real_commits_and_recover_from_creation_rollback(
    engine: Engine,
) -> None:
    with engine.connect() as connection:
        session = Session(bind=connection)
        session.execute(text("DROP TABLE IF EXISTS tmp_tabular_entity_changes"))
        session.execute(text("DROP TABLE IF EXISTS tmp_tabular_entity_updates"))
        session.commit()
        connection.info.pop(existing_entity_updates._SCRATCH_STATE_KEY, None)

        statements: list[str] = []

        def record_statement(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)

        event.listen(connection, "before_cursor_execute", record_statement)
        try:
            existing_entity_updates._ensure_scratch_tables(session)
            session.commit()
            existing_entity_updates._ensure_scratch_tables(session)
            assert (
                session.execute(
                    text("SELECT to_regclass('pg_temp.tmp_tabular_entity_changes')")
                ).scalar_one()
                == "tmp_tabular_entity_changes"
            )

            connection.info.pop(existing_entity_updates._SCRATCH_STATE_KEY, None)
            session.execute(text("DROP TABLE tmp_tabular_entity_changes"))
            session.execute(text("DROP TABLE tmp_tabular_entity_updates"))
            session.commit()
            statements.clear()
            existing_entity_updates._ensure_scratch_tables(session)
            session.rollback()
            existing_entity_updates._ensure_scratch_tables(session)
        finally:
            session.rollback()
            event.remove(connection, "before_cursor_execute", record_statement)
            session.close()

    assert sum("CREATE TEMPORARY TABLE" in statement for statement in statements) == 4


def test_reusable_stage_preserves_all_change_masks_and_retry_isolation(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = (
        "Name",
        "Properties",
        "Audit",
        "Name and properties",
        "Name and audit",
        "Properties and audit",
        "All",
        "Unchanged",
        "Revive",
        "Merged",
    )
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="account",
            canonical_name=name,
            aliases=[name],
            properties={"region": "NA", "retained": True},
            context_summary="original",
            source_locator={"row_key": name.lower()},
            output_locator={"property": "region"},
        )
        for name in names
    ]
    entities[-2].archived_at = utcnow() - timedelta(days=1)
    entities[-1].archived_at = utcnow() - timedelta(days=1)
    db_session.add_all(entities)
    db_session.commit()

    merged_id = entities[-1].id
    monkeypatch.setattr(
        existing_entity_updates,
        "resolution_merged_member_ids",
        lambda *_args, **_kwargs: {merged_id},
    )
    values = [tabular_entity_value(entity) for entity in entities]
    values[0]["canonical_name"] = "Name changed"
    values[0]["source_locator"] = {"row_key": "name-new"}
    values[1]["properties"] = {"region": "EU"}
    values[2]["output_locator"] = {"property": "new-region"}
    values[2]["projector_id"] = "tabular_entity_projector:current-mapping"
    values[2]["write_scope"] = "tabular:current-mapping"
    values[2]["source_locator"] = {"row_key": "audit-new"}
    values[3]["canonical_name"] = "Name and properties changed"
    values[3]["properties"] = {"region": "APAC"}
    values[4]["canonical_name"] = "Name and audit changed"
    values[4]["output_locator"] = {"property": "name-audit-region"}
    values[5]["properties"] = {"region": "LATAM"}
    values[5]["output_locator"] = {"property": "properties-audit-region"}
    values[6]["canonical_name"] = "All changed"
    values[6]["properties"] = {"region": "MEA"}
    values[6]["output_locator"] = {"property": "all-region"}

    def load_entity(entity_id: uuid.UUID) -> Entity:
        entity = db_session.get(Entity, entity_id)
        assert entity is not None
        return entity

    statements: list[str] = []

    def record_statement(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", record_statement)
    try:
        changed = existing_entity_updates.persist_existing_tabular_entity_updates(
            db_session, values=values
        )
        db_session.commit()
        assert (
            db_session.execute(text("SELECT count(*) FROM tmp_tabular_entity_updates")).scalar_one()
            == 0
        )
        assert (
            db_session.execute(text("SELECT count(*) FROM tmp_tabular_entity_changes")).scalar_one()
            == 0
        )
        db_session.expire_all()
        first_statement_count = len(statements)

        rerun_values = [tabular_entity_value(load_entity(entity.id)) for entity in entities]
        rerun_changed = existing_entity_updates.persist_existing_tabular_entity_updates(
            db_session, values=rerun_values
        )
        db_session.commit()
    finally:
        event.remove(bind, "before_cursor_execute", record_statement)

    assert changed == {entity.id for entity in entities[:7]} | {entities[-2].id}
    assert rerun_changed == set()
    assert load_entity(entities[0].id).canonical_name == "Name changed"
    assert "Name changed" in load_entity(entities[0].id).aliases
    assert load_entity(entities[0].id).source_locator == {"row_key": "name-new"}
    assert load_entity(entities[1].id).properties == {
        "region": "EU",
        "retained": True,
    }
    assert load_entity(entities[2].id).output_locator == {"property": "new-region"}
    assert load_entity(entities[2].id).source_locator == {"row_key": "audit-new"}
    assert load_entity(entities[2].id).projector_id == "tabular_entity_projector:current-mapping"
    assert load_entity(entities[2].id).write_scope == "tabular:current-mapping"
    assert load_entity(entities[3].id).canonical_name == "Name and properties changed"
    assert load_entity(entities[3].id).properties["region"] == "APAC"
    assert load_entity(entities[4].id).canonical_name == "Name and audit changed"
    assert load_entity(entities[4].id).output_locator == {"property": "name-audit-region"}
    assert load_entity(entities[5].id).properties["region"] == "LATAM"
    assert load_entity(entities[5].id).output_locator == {"property": "properties-audit-region"}
    assert load_entity(entities[6].id).canonical_name == "All changed"
    assert load_entity(entities[6].id).properties["region"] == "MEA"
    assert load_entity(entities[6].id).output_locator == {"property": "all-region"}
    assert load_entity(entities[-2].id).archived_at is None
    assert load_entity(merged_id).archived_at is not None

    first_statements = statements[:first_statement_count]
    second_statements = statements[first_statement_count:]
    assert not any("DROP TABLE" in statement for statement in statements)
    assert (
        sum(
            "CREATE TEMPORARY TABLE" in item and "tmp_tabular_entity_" in item
            for item in statements
        )
        <= 2
    )
    assert not any("CREATE TEMPORARY TABLE" in item for item in second_statements)
    assert sum("information_schema.columns" in item for item in statements) <= 1
    assert not any("information_schema.columns" in item for item in second_statements)
    assert sum(item.startswith("TRUNCATE tmp_tabular_entity_updates") for item in statements) == 4
    assert sum("INSERT INTO tmp_tabular_entity_changes" in item for item in statements) == 2
    assert sum("MERGE INTO entities AS entity" in item for item in first_statements) == 1
    assert not any("MERGE INTO entities AS entity" in item for item in second_statements)
    assert first_statements


def test_existing_entity_update_requires_exact_project_and_tenant_scope(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Scoped",
        aliases=["Scoped"],
        properties={},
    )
    db_session.add(entity)
    db_session.commit()
    monkeypatch.setattr(
        existing_entity_updates,
        "resolution_merged_member_ids",
        lambda *_args, **_kwargs: set(),
    )

    wrong_project = tabular_entity_value(entity)
    wrong_project["project_id"] = uuid.uuid4()
    wrong_project["canonical_name"] = "Wrong project"
    assert (
        existing_entity_updates.persist_existing_tabular_entity_updates(
            db_session, values=[wrong_project]
        )
        == set()
    )

    wrong_tenant = tabular_entity_value(entity)
    wrong_tenant["tenant_id"] = uuid.uuid4()
    wrong_tenant["canonical_name"] = "Wrong tenant"
    assert (
        existing_entity_updates.persist_existing_tabular_entity_updates(
            db_session, values=[wrong_tenant]
        )
        == set()
    )
    wrong_branch = tabular_entity_value(entity)
    wrong_branch["project_branch_id"] = uuid.uuid4()
    wrong_branch["canonical_name"] = "Wrong branch"
    assert (
        existing_entity_updates.persist_existing_tabular_entity_updates(
            db_session, values=[wrong_branch]
        )
        == set()
    )
    db_session.commit()
    db_session.expire_all()

    stored = db_session.get(Entity, entity.id)
    assert stored is not None
    assert stored.canonical_name == "Scoped"


def test_existing_entity_update_replaces_nested_property_values_without_false_skip(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A nested JSON object is compared at the top level, like ``jsonb ||``."""
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Nested",
        aliases=["Nested"],
        properties={"profile": {"kept": True, "removed": True}},
    )
    db_session.add(entity)
    db_session.commit()
    monkeypatch.setattr(
        existing_entity_updates,
        "resolution_merged_member_ids",
        lambda *_args, **_kwargs: set(),
    )

    value = tabular_entity_value(entity)
    value["properties"] = {"profile": {"kept": True}}
    changed = existing_entity_updates.persist_existing_tabular_entity_updates(
        db_session, values=[value]
    )
    db_session.commit()
    db_session.expire_all()

    assert changed == {entity.id}
    stored = db_session.get(Entity, entity.id)
    assert stored is not None
    assert stored.properties == {"profile": {"kept": True}}


def test_existing_entity_update_repairs_output_in_same_source_transaction(
    db_session: Session,
    project: Project,
) -> None:
    source_transaction_id = uuid.uuid4()
    source_mapping_id = uuid.uuid4()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Current source",
        aliases=["Current source"],
        properties={
            "_tabular": {
                "source_transaction_id": str(source_transaction_id),
            }
        },
        source_mapping_id=source_mapping_id,
    )
    db_session.add(entity)
    db_session.commit()

    value = tabular_entity_value(entity)
    value["source_mapping_id"] = source_mapping_id
    value["properties"] = {
        "_tabular": {
            "source_transaction_id": str(source_transaction_id),
            "row_key": "current-source",
        }
    }
    assert existing_entity_updates.persist_existing_tabular_entity_updates(
        db_session, values=[value]
    ) == {entity.id}
    db_session.expire_all()
    repaired = db_session.get(Entity, entity.id)
    assert repaired is not None
    assert repaired.properties["_tabular"]["row_key"] == "current-source"


def test_existing_entity_update_does_not_skip_new_mapping_version(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_transaction_id = uuid.uuid4()
    original_mapping_id = uuid.uuid4()
    replacement_mapping_id = uuid.uuid4()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Mapping version",
        aliases=["Mapping version"],
        properties={
            "_tabular": {"source_transaction_id": str(source_transaction_id)},
        },
        source_mapping_id=original_mapping_id,
    )
    db_session.add(entity)
    db_session.commit()
    monkeypatch.setattr(
        existing_entity_updates,
        "resolution_merged_member_ids",
        lambda *_args, **_kwargs: set(),
    )

    value = tabular_entity_value(entity)
    value["source_mapping_id"] = replacement_mapping_id
    value["properties"] = {
        "_tabular": {
            "source_transaction_id": str(source_transaction_id),
            "row_key": "mapping-version",
        }
    }
    changed = existing_entity_updates.persist_existing_tabular_entity_updates(
        db_session, values=[value]
    )
    db_session.commit()
    db_session.expire_all()

    assert changed == {entity.id}
    stored = db_session.get(Entity, entity.id)
    assert stored is not None
    assert stored.source_mapping_id == replacement_mapping_id
