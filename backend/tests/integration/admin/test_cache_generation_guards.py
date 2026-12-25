"""Real DML, independent writers and catalog changes exercise generation guards."""
# ruff: noqa: F811

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.core.io.postgres_copy import copy_buffer_into
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.tabular_mapping.materialization.recovery_cache_generation import (
    cache_generation_schema_revision,
    lock_cache_generation,
)
from backend.tests.integration.pipelines.test_recovery_timeline_revision import (
    _legacy_fixture,
    committed_project,  # noqa: F401
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("layout", ["legacy", "normalized"])
@pytest.mark.parametrize("damage", ["update", "delete", "replace", "insert"])
def test_generations_detect_committed_cache_writes_without_timestamp_change(
    committed_project, monkeypatch, layout, damage
):
    session, project = committed_project
    mapping, binding, reference, legacy, normalized = _legacy_fixture(session, project, monkeypatch)
    cache = legacy if layout == "legacy" else normalized
    snapshot = cache.model_dump()
    ref_snapshot = reference.model_dump()
    cache_generation_schema_revision(session)
    before = lock_cache_generation(
        session, mapping=mapping, entity_id=binding["entity_id"], create=True
    )
    before.require_held(session, mapping, binding["entity_id"])
    revision = before.revision
    session.commit()
    with pytest.raises(ValueError, match="transaction or scope"):
        before.require_held(session, mapping, binding["entity_id"])
    with session.get_bind().begin() as other:
        if damage == "update":
            other.execute(
                text("UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE id=:id"),
                {"id": cache.id},
            )
        elif damage in {"delete", "replace"}:
            other.execute(
                text("DELETE FROM entity_timeseries_cache WHERE id=:id"), {"id": cache.id}
            )
    if damage in {"replace", "insert"}:
        if damage == "replace":
            session.expunge(cache)
        if damage == "insert":
            snapshot.update(id=uuid.uuid4(), property_name="extra")
            if layout == "legacy":
                extra_ref = EntityTimeSeriesPropertyRef(
                    **{**ref_snapshot, "id": uuid.uuid4(), "property_name": "extra"}
                )
                session.add(extra_ref)
                session.flush()
                snapshot["ref_id"] = extra_ref.id
        session.add(EntityTimeSeriesCache(**snapshot))
        session.commit()
    after = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    assert after.revision != revision and after.revision[0] > revision[0]
    session.rollback()


@pytest.mark.parametrize("layout", ["legacy", "normalized"])
def test_generation_shared_lock_blocks_real_independent_cache_writer(
    committed_project, monkeypatch, layout
):
    session, project = committed_project
    mapping, binding, _, legacy, normalized = _legacy_fixture(session, project, monkeypatch)
    cache_id = (legacy if layout == "legacy" else normalized).id
    session.rollback()
    guard = lock_cache_generation(
        session, mapping=mapping, entity_id=binding["entity_id"], create=True
    )
    guard.require_held(session, mapping, binding["entity_id"])
    with session.get_bind().connect() as other:
        other.execute(text("SET LOCAL lock_timeout='100ms'"))
        with pytest.raises(OperationalError, match="lock timeout"):
            other.execute(
                text("UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE id=:id"),
                {"id": cache_id},
            )
        other.rollback()
    session.rollback()


@pytest.mark.parametrize("field", ["project_id", "tenant_id", "project_branch_id"])
def test_guard_scope_and_guard_row_replacement_fail_closed(committed_project, monkeypatch, field):
    session, project = committed_project
    mapping, binding, _, _, _ = _legacy_fixture(session, project, monkeypatch)
    entity = binding["entity_id"]
    original = lock_cache_generation(session, mapping=mapping, entity_id=entity, create=True)
    revision = original.revision
    session.commit()
    foreign = SimpleNamespace(
        id=mapping.id,
        project_id=mapping.project_id,
        tenant_id=mapping.tenant_id,
        project_branch_id=mapping.project_branch_id,
    )
    setattr(foreign, field, uuid.uuid4())
    with pytest.raises(ValueError, match="outside recovery scope"):
        lock_cache_generation(session, mapping=foreign, entity_id=entity, create=True)
    session.rollback()
    session.execute(
        text("DELETE FROM entity_timeseries_cache_generations WHERE entity_id=:entity"),
        {"entity": entity},
    )
    session.commit()
    with pytest.raises(ValueError, match="missing"):
        lock_cache_generation(session, mapping=mapping, entity_id=entity)
    session.rollback()
    replacement = lock_cache_generation(session, mapping=mapping, entity_id=entity, create=True)
    assert replacement.revision != revision
    session.rollback()


@pytest.mark.parametrize("event", ["insert", "update", "delete", "truncate"])
def test_trigger_disable_and_reenable_cannot_preserve_schema_revision(
    committed_project, monkeypatch, event
):
    session, project = committed_project
    _legacy_fixture(session, project, monkeypatch)
    before = cache_generation_schema_revision(session)
    session.commit()
    trigger = f"trg_cache_generation_{event}"
    with schema_owner(session):
        session.execute(text(f"ALTER TABLE entity_timeseries_cache DISABLE TRIGGER {trigger}"))
    with pytest.raises(ValueError, match="tracking changed"):
        cache_generation_schema_revision(session)
    with schema_owner(session):
        session.execute(
            text(f"ALTER TABLE entity_timeseries_cache ENABLE ALWAYS TRIGGER {trigger}")
        )
    assert cache_generation_schema_revision(session) != before
    session.rollback()


def test_bulk_insert_is_one_generation_and_rollback_preserves_it(committed_project, monkeypatch):
    session, project = committed_project
    mapping, binding, _, _, normalized = _legacy_fixture(session, project, monkeypatch)
    before = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    revision = before.revision
    columns = [column.name for column in EntityTimeSeriesCache.__table__.columns]
    values = [
        "gen_random_uuid()"
        if name == "id"
        else "'bulk-'||n.i"
        if name == "property_name"
        else f'r."{name}"'
        for name in columns
    ]
    names = ",".join(f'"{name}"' for name in columns)
    session.execute(
        text(
            f"INSERT INTO entity_timeseries_cache({names}) SELECT {','.join(values)} "
            "FROM entity_timeseries_cache r CROSS JOIN generate_series(1,256) n(i) WHERE r.id=:id"
        ),
        {"id": normalized.id},
    )
    after = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    assert after.revision[0] == revision[0] + 1
    session.rollback()
    restored = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    assert restored.revision == revision
    session.rollback()


def test_truncate_invalidates_existing_guard_and_is_transactional(committed_project, monkeypatch):
    session, project = committed_project
    mapping, binding, _, _, _ = _legacy_fixture(session, project, monkeypatch)
    before = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    revision = before.revision
    with schema_owner(session):
        session.execute(text("TRUNCATE entity_timeseries_cache"))
    after = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    assert after.revision[0] == revision[0] + 1
    session.rollback()
    assert (
        lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"]).revision
        == revision
    )
    session.rollback()


def test_cache_schema_lock_blocks_independent_trigger_disable(committed_project, monkeypatch):
    session, project = committed_project
    mapping, binding, _, _, _ = _legacy_fixture(session, project, monkeypatch)
    lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    with session.get_bind().connect() as other, schema_owner(other):
        other.execute(text("SET LOCAL lock_timeout='100ms'"))
        with pytest.raises(OperationalError, match="lock timeout"):
            trigger = "trg_cache_generation_update"
            other.execute(text(f"ALTER TABLE entity_timeseries_cache DISABLE TRIGGER {trigger}"))
        other.rollback()
    session.rollback()


def test_other_mapping_cache_writes_do_not_invalidate_this_owner(committed_project, monkeypatch):
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef

    session, project = committed_project
    mapping, binding, _, _, normalized = _legacy_fixture(session, project, monkeypatch)
    other_mapping = TabularOntologyMapping(
        **{**mapping.model_dump(), "id": uuid.uuid4(), "version": mapping.version + 1}
    )
    source = session.get(EntityTimeSeriesSourceRef, binding["source_id"])
    other_source = EntityTimeSeriesSourceRef(
        **{**source.model_dump(), "id": uuid.uuid4(), "mapping_id": other_mapping.id}
    )
    other_cache = EntityTimeSeriesCache(
        **{
            **normalized.model_dump(),
            "id": uuid.uuid4(),
            "mapping_id": other_mapping.id,
            "source_ref_id": other_source.id,
        }
    )
    session.add(other_mapping)
    session.flush()
    session.add(other_source)
    session.flush()
    session.add(other_cache)
    session.commit()
    original = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    revision = original.revision
    session.execute(
        text("UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE id=:id"),
        {"id": other_cache.id},
    )
    assert (
        lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"]).revision
        == revision
    )
    session.rollback()


def test_replica_session_cache_writes_still_advance_generation(committed_project, monkeypatch):
    session, project = committed_project
    mapping, binding, _, _, normalized = _legacy_fixture(session, project, monkeypatch)
    before = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    revision, key = before.revision, normalized.id
    session.commit()
    with session.get_bind().begin() as other, schema_owner(other):
        other.execute(text("SET LOCAL session_replication_role='replica'"))
        other.execute(
            text("UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE id=:id"),
            {"id": key},
        )
    assert (
        lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"]).revision[0]
        == revision[0] + 1
    )
    session.rollback()


def test_altered_trigger_function_body_is_rejected(committed_project, monkeypatch):
    session, project = committed_project
    _legacy_fixture(session, project, monkeypatch)
    before = cache_generation_schema_revision(session)
    with schema_owner(session):
        session.execute(
            text("""
            CREATE OR REPLACE FUNCTION cache_generation_update() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN RETURN NULL; END; $$
        """)
        )
    with pytest.raises(ValueError, match="tracking changed"):
        cache_generation_schema_revision(session)
    session.rollback()
    assert cache_generation_schema_revision(session) == before
    session.rollback()


def test_binary_copy_tracks_one_generation_for_all_rows(committed_project, monkeypatch):
    import io

    session, project = committed_project
    mapping, binding, _, _, normalized = _legacy_fixture(session, project, monkeypatch)
    revision = lock_cache_generation(
        session, mapping=mapping, entity_id=binding["entity_id"]
    ).revision
    columns = [column.name for column in EntityTimeSeriesCache.__table__.columns]
    values = [
        "gen_random_uuid()"
        if name == "id"
        else "'copied-'||n.i"
        if name == "property_name"
        else f'r."{name}"'
        for name in columns
    ]
    # IDs are fixture-generated UUIDs; all columns come from the registered model.
    export = (
        f"COPY (SELECT {','.join(values)} FROM entity_timeseries_cache r "
        f"CROSS JOIN generate_series(1,256) n(i) WHERE r.id='{normalized.id}'::uuid) "
        "TO STDOUT WITH (FORMAT BINARY)"
    )
    names = ",".join(f'"{name}"' for name in columns)
    raw = session.connection().connection.driver_connection
    with raw.cursor() as cursor:
        buffer = io.BytesIO()
        cursor.copy_expert(export, buffer)
        buffer.seek(0)
        # The bulk writers' COPY path, which stages and inserts when row
        # security applies to the caller.
        copy_buffer_into(
            cursor,
            table_sql="entity_timeseries_cache",
            column_sql=names,
            buffer=buffer,
            binary=True,
        )
    after = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    assert after.revision[0] == revision[0] + 1
    session.rollback()


@pytest.mark.parametrize("anchor", ["header", "normalized", "legacy"])
def test_cache_owner_movement_invalidates_old_and_new_mapping_guards(
    committed_project, monkeypatch, anchor
):
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef

    session, project = committed_project
    mapping, binding, ref, legacy, normalized = _legacy_fixture(session, project, monkeypatch)
    other = TabularOntologyMapping(
        **{**mapping.model_dump(), "id": uuid.uuid4(), "version": mapping.version + 1}
    )
    source = session.get(EntityTimeSeriesSourceRef, binding["source_id"])
    new_source = EntityTimeSeriesSourceRef(
        **{**source.model_dump(), "id": uuid.uuid4(), "mapping_id": other.id}
    )
    new_ref = EntityTimeSeriesPropertyRef(
        **{**ref.model_dump(), "id": uuid.uuid4(), "mapping_id": other.id}
    )
    session.add(other)
    session.flush()
    session.add_all([new_source, new_ref])
    session.commit()
    before = [
        lock_cache_generation(
            session, mapping=m, entity_id=binding["entity_id"], create=True
        ).revision
        for m in (mapping, other)
    ]
    if anchor == "header":
        column, key, target = "mapping_id", normalized.id, other.id
    elif anchor == "normalized":
        column, key, target = "source_ref_id", normalized.id, new_source.id
    else:
        column, key, target = "ref_id", legacy.id, new_ref.id
    session.execute(
        text(f"UPDATE entity_timeseries_cache SET {column}=:target WHERE id=:id"),
        {"target": target, "id": key},
    )
    after = [
        lock_cache_generation(session, mapping=m, entity_id=binding["entity_id"]).revision
        for m in (mapping, other)
    ]
    assert all(a[0] == b[0] + 1 for a, b in zip(after, before, strict=True))
    session.rollback()


def test_upsert_mutation_and_empty_cache_owner_are_guarded(committed_project, monkeypatch):
    session, project = committed_project
    mapping, binding, _, legacy, normalized = _legacy_fixture(session, project, monkeypatch)
    before = lock_cache_generation(
        session, mapping=mapping, entity_id=binding["entity_id"]
    ).revision
    values = normalized.model_dump()
    from sqlalchemy.dialects.postgresql import insert

    session.execute(
        insert(EntityTimeSeriesCache.__table__)
        .values(**values)
        .on_conflict_do_update(index_elements=["id"], set_={"updated_at": normalized.updated_at})
    )
    after = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"]).revision
    assert after[0] > before[0]
    session.execute(
        text("DELETE FROM entity_timeseries_cache WHERE id=ANY(CAST(:ids AS uuid[]))"),
        {"ids": [legacy.id, normalized.id]},
    )
    empty = lock_cache_generation(session, mapping=mapping, entity_id=binding["entity_id"])
    assert empty.revision[0] > after[0]
    empty.require_held(session, mapping, binding["entity_id"])
    session.rollback()


def test_rolled_back_savepoint_cannot_claim_a_held_generation_lock(committed_project, monkeypatch):
    session, project = committed_project
    mapping, binding, _, _, normalized = _legacy_fixture(session, project, monkeypatch)
    entity, key = binding["entity_id"], normalized.id
    session.rollback()
    with session.begin():
        point = session.begin_nested()
        guard = lock_cache_generation(session, mapping=mapping, entity_id=entity)
        guard.require_held(session, mapping, entity)
        point.rollback()
        with pytest.raises(ValueError, match="transaction or scope"):
            guard.require_held(session, mapping, entity)
        # PostgreSQL actually released the savepoint's lock: the independent
        # writer commits while the outer transaction remains live.
        with session.get_bind().begin() as other:
            other.execute(text("SET LOCAL lock_timeout='100ms'"))
            other.execute(
                text("UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE id=:id"),
                {"id": key},
            )
