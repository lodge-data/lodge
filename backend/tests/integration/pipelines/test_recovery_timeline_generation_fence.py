"""Generation traversal retains real locks, full value proofs and extra-row detection."""
# ruff: noqa: F811

import sqlite3
import uuid
from contextlib import closing

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_cache_fence import (
    TimelineCacheFence,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_revision import (
    timeline_output_revisions,
)
from backend.tests.integration.pipelines.test_recovery_timeline_revision import (
    _legacy_fixture,
    committed_project,  # noqa: F401
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("layout", ["legacy", "normalized"])
def test_generation_fence_holds_locks_from_actual_independent_connection(
    committed_project,
    monkeypatch,
    layout,
):
    session, project = committed_project
    mapping, binding, _, legacy, normalized = _legacy_fixture(session, project, monkeypatch)
    key = (legacy if layout == "legacy" else normalized).id
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        args = dict(
            mapping=mapping, bindings=[binding], check_cancel=lambda: None, cache_fence=proof
        )
        proof.begin_source(session, mapping=mapping, binding=binding)
        before = timeline_output_revisions(session, **args)
        session.commit()
        proof.seal([binding["source_id"]])
        with pytest.raises(ValueError, match="has not completed"):
            timeline_output_revisions(session, **args)
        assert proof.verify(session, mapping=mapping, progress_callback=lambda *_: None) == 1
        assert timeline_output_revisions(session, **args) == before
        with session.get_bind().connect() as other:
            other.execute(text("SET LOCAL lock_timeout='100ms'"))
            with pytest.raises(OperationalError, match="lock timeout"):
                other.execute(
                    text("UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE id=:id"),
                    {"id": key},
                )
            other.rollback()
        session.rollback()


@pytest.mark.parametrize("layout", ["legacy", "normalized"])
@pytest.mark.parametrize("damage", ["update", "delete", "replace"])
def test_generation_fence_rejects_changed_output_between_committed_phases(
    committed_project,
    monkeypatch,
    layout,
    damage,
):
    session, project = committed_project
    mapping, binding, _, legacy, normalized = _legacy_fixture(session, project, monkeypatch)
    cache = legacy if layout == "legacy" else normalized
    key = cache.id
    snapshot = cache.model_dump()
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        proof.begin_source(session, mapping=mapping, binding=binding)
        timeline_output_revisions(
            session,
            mapping=mapping,
            bindings=[binding],
            check_cancel=lambda: None,
            cache_fence=proof,
        )
        session.commit()
        proof.seal([binding["source_id"]])
        with session.get_bind().begin() as other:
            sql = (
                "UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE id=:id"
                if damage == "update"
                else "DELETE FROM entity_timeseries_cache WHERE id=:id"
            )
            other.execute(text(sql), {"id": key})
        if damage == "replace":
            session.add(EntityTimeSeriesCache(**snapshot))
            session.commit()
        with pytest.raises(ValueError, match="output changed"):
            proof.verify(session, mapping=mapping, progress_callback=lambda *_: None)
        assert not proof.verified
        session.rollback()


def test_final_metadata_rejects_new_normalized_row_outside_captured_coverage(
    committed_project,
    monkeypatch,
):
    session, project = committed_project
    mapping, binding, _, _, normalized = _legacy_fixture(session, project, monkeypatch)
    snapshot = normalized.model_dump()
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        args = dict(
            mapping=mapping, bindings=[binding], check_cancel=lambda: None, cache_fence=proof
        )
        proof.begin_source(session, mapping=mapping, binding=binding)
        timeline_output_revisions(session, **args)
        session.commit()
        proof.seal([binding["source_id"]])
        session.add(
            EntityTimeSeriesCache(**{**snapshot, "id": uuid.uuid4(), "property_name": "extra"})
        )
        session.commit()
        with pytest.raises(ValueError, match="output changed"):
            proof.verify(session, mapping=mapping, progress_callback=lambda *_: None)
        session.rollback()


@pytest.mark.parametrize("damage", ["update", "add"])
def test_final_metadata_rejects_changed_reference_membership(
    committed_project, monkeypatch, damage
):
    from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef

    session, project = committed_project
    mapping, binding, reference, _, _ = _legacy_fixture(session, project, monkeypatch)
    snapshot = reference.model_dump()
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        args = dict(
            mapping=mapping, bindings=[binding], check_cancel=lambda: None, cache_fence=proof
        )
        proof.begin_source(session, mapping=mapping, binding=binding)
        before = timeline_output_revisions(session, **args)
        session.commit()
        proof.seal([binding["source_id"]])
        if damage == "update":
            with session.get_bind().begin() as other:
                other.execute(
                    text(
                        "UPDATE entity_timeseries_property_refs "
                        "SET updated_at=updated_at WHERE id=:id"
                    ),
                    {"id": snapshot["id"]},
                )
        else:
            session.add(
                EntityTimeSeriesPropertyRef(
                    **{**snapshot, "id": uuid.uuid4(), "property_name": "extra"}
                )
            )
            session.commit()
        proof.verify(session, mapping=mapping, progress_callback=lambda *_: None)
        if damage == "add":
            with pytest.raises(ValueError, match="legacy reference coverage changed"):
                timeline_output_revisions(session, **args)
        else:
            assert timeline_output_revisions(session, **args) != before
        session.rollback()


def test_final_fence_rejects_a_rolled_back_savepoint(committed_project, monkeypatch):
    session, project = committed_project
    mapping, binding, _, _, _ = _legacy_fixture(session, project, monkeypatch)
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        proof.begin_source(session, mapping=mapping, binding=binding)
        timeline_output_revisions(
            session,
            mapping=mapping,
            bindings=[binding],
            check_cancel=lambda: None,
            cache_fence=proof,
        )
        session.commit()
        proof.seal([binding["source_id"]])
        point = session.begin_nested()
        proof.verify(session, mapping=mapping, progress_callback=lambda *_: None)
        proof.require_final_transaction(session)
        point.rollback()
        with pytest.raises(ValueError, match="lost its final transaction"):
            proof.require_final_transaction(session)
        session.rollback()


@pytest.mark.parametrize("layout", ["legacy", "normalized"])
def test_reference_cascade_without_header_still_fails_complete_metadata_fence(
    committed_project, monkeypatch, layout
):
    session, project = committed_project
    mapping, binding, reference, legacy, normalized = _legacy_fixture(session, project, monkeypatch)
    session.execute(
        text("UPDATE entity_timeseries_cache SET mapping_id=NULL WHERE id=:id"),
        {"id": (legacy if layout == "legacy" else normalized).id},
    )
    session.commit()
    key = reference.id if layout == "legacy" else binding["source_id"]
    table = (
        "entity_timeseries_property_refs" if layout == "legacy" else "entity_timeseries_source_refs"
    )
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        args = dict(
            mapping=mapping, bindings=[binding], check_cancel=lambda: None, cache_fence=proof
        )
        proof.begin_source(session, mapping=mapping, binding=binding)
        timeline_output_revisions(session, **args)
        session.commit()
        proof.seal([binding["source_id"]])
        with session.get_bind().begin() as other:
            other.execute(text(f"DELETE FROM {table} WHERE id=:id"), {"id": key})
        # The deleted reference may no longer resolve a null-header cache owner
        # inside its cascade trigger. The required non-cache fence still rejects
        # the missing reference/source; generation equality never certifies it.
        proof.verify(session, mapping=mapping, progress_callback=lambda *_: None)
        with pytest.raises(ValueError, match="revision coverage|legacy reference coverage"):
            timeline_output_revisions(session, **args)
        session.rollback()
