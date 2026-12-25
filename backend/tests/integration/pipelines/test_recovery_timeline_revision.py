"""Revision fences detect intervening writes even with unchanged timestamps."""

import sqlite3
import uuid
from contextlib import closing

import pytest
from sqlalchemy import event, text
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_cache_fence import (
    TimelineCacheFence,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_revision import (
    timeline_output_revision,
    timeline_output_revisions,
)
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.tests.integration.tabular.test_materialization_progress_lock_through_completion import (
    committed_project,  # noqa: F401
)
from backend.tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "changed",
    [
        None,
        "entities",
        "entity_tabular_contributions",
        "entity_timeseries_cache",
        "entity_timeseries_source_refs",
        "entity_timeseries_property_definitions",
        "missing_matrix",
        "extra_matrix",
        "missing_normalized",
        "owner_mapping",
        "owner_contribution",
        "missing_owner",
    ],
)
def test_revision_fence_detects_committed_writes_without_timestamp_change(
    db_session, project, monkeypatch, changed
):
    _, source, _, mapping, _ = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    contribution = db_session.exec(
        select(EntityTabularContribution).where(EntityTabularContribution.mapping_id == mapping.id)
    ).one()
    binding = dict(
        source_id=source.id,
        entity_id=source.entity_id,
        contribution_id=contribution.id,
        identity_filter=source.identity_filter,
    )
    if changed in {"owner_mapping", "owner_contribution", "missing_owner"}:
        db_session.refresh(mapping)
        owner = TabularOntologyMapping(
            **{**mapping.model_dump(), "id": uuid.uuid4(), "version": mapping.version + 1}
        )
        db_session.add(owner)
        db_session.flush()
        db_session.refresh(contribution)
        witness = EntityTabularContribution(
            **{**contribution.model_dump(), "id": uuid.uuid4(), "mapping_id": owner.id}
        )
        db_session.add(witness)
        db_session.flush()
        binding["shared_owner"] = {"mapping_id": owner.id, "contribution_id": witness.id}
    db_session.commit()
    args = dict(mapping=mapping, binding=binding, check_cancel=lambda: None)
    before = timeline_output_revision(db_session, **args)
    assert (
        timeline_output_revisions(
            db_session, mapping=mapping, bindings=[binding] * 32, check_cancel=lambda: None
        )
        == [before] * 32
    )
    db_session.commit()
    if changed == "missing_matrix":
        db_session.execute(
            text("DELETE FROM entity_timeseries_source_cache WHERE source_ref_id=:id"),
            {"id": source.id},
        )
    elif changed == "extra_matrix":
        from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesSourceCache

        matrix = db_session.exec(
            select(EntityTimeSeriesSourceCache).where(
                EntityTimeSeriesSourceCache.source_ref_id == source.id
            )
        ).one()
        db_session.add(
            EntityTimeSeriesSourceCache(
                **{**matrix.model_dump(), "timestamp_column": "another_time"}
            )
        )
    elif changed == "missing_normalized":
        db_session.execute(
            text("DELETE FROM entity_timeseries_cache WHERE source_ref_id=:id"), {"id": source.id}
        )
    elif changed in {"owner_mapping", "owner_contribution", "missing_owner"}:
        if changed == "missing_owner":
            db_session.delete(witness)
        else:
            table = (
                "tabular_ontology_mappings"
                if changed == "owner_mapping"
                else "entity_tabular_contributions"
            )
            key = owner.id if changed == "owner_mapping" else witness.id
            db_session.execute(
                text(f"UPDATE {table} SET updated_at=updated_at WHERE id=:id"), {"id": key}
            )
    elif changed:
        fields = {
            "entities": ("canonical_name", "id", source.entity_id),
            "entity_tabular_contributions": ("source_columns", "id", contribution.id),
            "entity_timeseries_cache": ("value_number", "mapping_id", mapping.id),
            "entity_timeseries_source_refs": ("identity_filter", "id", source.id),
            "entity_timeseries_property_definitions": ("value_column", "mapping_id", mapping.id),
        }
        field, key, value = fields[changed]
        # Only the physical row version changes; both content and updated_at stay identical.
        db_session.execute(
            text(f"UPDATE {changed} SET {field}={field} WHERE {key}=:id"), {"id": value}
        )
    db_session.commit()
    if changed in {"missing_matrix", "extra_matrix", "missing_owner"}:
        with pytest.raises(ValueError, match="revision coverage"):
            timeline_output_revisions(
                db_session, mapping=mapping, bindings=[binding] * 32, check_cancel=lambda: None
            )
    else:
        after = timeline_output_revisions(
            db_session, mapping=mapping, bindings=[binding] * 32, check_cancel=lambda: None
        )
        assert len(set(after)) == 1
        after = after[0]
        assert (after == before) == (changed is None)
    assert not db_session.dirty


def test_batched_fences_keep_mixed_owner_boundaries_and_bound_round_trips(
    db_session, project, monkeypatch
):
    _, source, _, mapping, _ = prepare(db_session, project, monkeypatch)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    contribution = db_session.exec(
        select(EntityTabularContribution).where(EntityTabularContribution.mapping_id == mapping.id)
    ).one()
    db_session.refresh(mapping)
    owner = TabularOntologyMapping(
        **{**mapping.model_dump(), "id": uuid.uuid4(), "version": mapping.version + 1}
    )
    db_session.add(owner)
    db_session.flush()
    db_session.refresh(contribution)
    witness = EntityTabularContribution(
        **{**contribution.model_dump(), "id": uuid.uuid4(), "mapping_id": owner.id}
    )
    db_session.add(witness)
    db_session.commit()
    binding = dict(
        source_id=source.id,
        entity_id=source.entity_id,
        contribution_id=contribution.id,
        identity_filter=source.identity_filter,
    )
    owned = {**binding, "shared_owner": {"mapping_id": owner.id, "contribution_id": witness.id}}
    kwargs = dict(mapping=mapping, check_cancel=lambda: None)
    expected = [timeline_output_revision(db_session, binding=b, **kwargs) for b in (binding, owned)]
    assert expected[0] != expected[1]
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", record)
    try:
        assert (
            timeline_output_revisions(db_session, bindings=[binding, owned] * 16, **kwargs)
            == expected * 16
        )
    finally:
        event.remove(connection, "before_cursor_execute", record)
    assert len(statements) == 11
    assert sum("FROM entity_timeseries_property_definitions " in sql for sql in statements) == 1
    for bindings in ([], [binding] * 33):
        with pytest.raises(ValueError, match="1 through 32"):
            timeline_output_revisions(db_session, bindings=bindings, **kwargs)
    bad = {**binding, "entity_id": uuid.uuid4()}
    with pytest.raises(ValueError, match="entity revision coverage"):
        timeline_output_revisions(db_session, bindings=[binding, bad], **kwargs)


def _legacy_fixture(session, project, monkeypatch):
    from backend.models.tables.tabular_ontology import (
        EntityTimeSeriesCache,
        EntityTimeSeriesPropertyRef,
    )

    _, source, _, mapping, virtual = prepare(session, project, monkeypatch)
    rebuild_cache_for_mapping(
        session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key

    ref = EntityTimeSeriesPropertyRef(
        **{
            **virtual.model_dump(),
            "identity_filter_key": _identity_filter_key(source.identity_filter),
        }
    )
    session.add(ref)
    session.flush()
    normalized = session.get(EntityTimeSeriesCache, virtual.id)
    legacy = EntityTimeSeriesCache(
        **{
            **normalized.model_dump(),
            "id": uuid.uuid4(),
            "ref_id": ref.id,
            "source_ref_id": None,
            "definition_fingerprint": None,
            "mapping_id": None,
        }
    )
    session.add(legacy)
    contribution = session.exec(
        select(EntityTabularContribution).where(EntityTabularContribution.mapping_id == mapping.id)
    ).one()
    binding = dict(
        source_id=source.id,
        entity_id=source.entity_id,
        contribution_id=contribution.id,
        identity_filter=source.identity_filter,
    )
    session.commit()
    for row in (mapping, ref, legacy, normalized):
        session.refresh(row)
    return mapping, binding, ref, legacy, normalized


@pytest.mark.parametrize("layout", ["legacy", "normalized"])
def test_cache_vector_fence_holds_real_row_locks(
    committed_project,  # noqa: F811
    monkeypatch,
    layout,
):
    from sqlalchemy.exc import OperationalError

    db_session, project = committed_project
    mapping, binding, _, legacy, normalized = _legacy_fixture(db_session, project, monkeypatch)
    key = (legacy if layout == "legacy" else normalized).id
    args = dict(mapping=mapping, bindings=[binding] * 32, check_cancel=lambda: None)
    before = timeline_output_revisions(db_session, **args)
    update = text("UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE id=:id")
    engine = db_session.get_bind()
    with engine.connect() as other:
        other.execute(text("SET LOCAL lock_timeout='100ms'"))
        with pytest.raises(OperationalError, match="lock timeout"):
            other.execute(update, {"id": key})
        other.rollback()
    db_session.commit()
    with engine.begin() as other:
        other.execute(update, {"id": key})
    after = timeline_output_revisions(db_session, **args)
    assert before != after
    assert len(set(after)) == 1


def test_cache_vector_rechecks_reference_membership(db_session, project, monkeypatch):
    from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
    from backend.modules.ontology.tabular_mapping.materialization import (
        recovery_timeline_revision as revision,
    )

    mapping, binding, ref, _, _ = _legacy_fixture(db_session, project, monkeypatch)
    original = revision._cache_revision_groups

    def insert_reference(session, **kwargs):
        result = original(session, **kwargs)
        if kwargs["column"] == "ref_id":
            session.add(
                EntityTimeSeriesPropertyRef(
                    **{
                        **ref.model_dump(),
                        "id": uuid.uuid4(),
                        "property_name": "new_property",
                    }
                )
            )
            session.flush()
        return result

    monkeypatch.setattr(revision, "_cache_revision_groups", insert_reference)
    with pytest.raises(ValueError, match="reference coverage changed"):
        timeline_output_revisions(
            db_session, mapping=mapping, bindings=[binding], check_cancel=lambda: None
        )


def test_cache_vector_enforces_per_binding_bound(db_session, project, monkeypatch):
    from backend.models.tables.tabular_ontology import EntityTimeSeriesCache

    mapping, binding, _, _, normalized = _legacy_fixture(db_session, project, monkeypatch)
    values = normalized.model_dump()
    db_session.add_all(
        [
            EntityTimeSeriesCache(
                **{
                    **values,
                    "id": uuid.uuid4(),
                    "property_name": f"extra_{i}",
                }
            )
            for i in range(1024)
        ]
    )
    db_session.flush()
    # Two duplicate owners raise the aggregate allowance to 2048; each still
    # exceeds its independent 1024-row bound.
    with pytest.raises(ValueError, match="normalized revision coverage"):
        timeline_output_revisions(
            db_session, mapping=mapping, bindings=[binding] * 2, check_cancel=lambda: None
        )


def test_full_cache_page_preserves_all_property_revisions(db_session, project, monkeypatch):
    from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesSourceCache
    from backend.models.tables.tabular_ontology import (
        EntityTimeSeriesCache,
        EntityTimeSeriesPropertyRef,
    )
    from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
    from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key

    mapping, binding, ref, _, normalized = _legacy_fixture(db_session, project, monkeypatch)
    source = db_session.get(EntityTimeSeriesSourceRef, binding["source_id"])
    matrix = db_session.exec(
        select(EntityTimeSeriesSourceCache).where(
            EntityTimeSeriesSourceCache.source_ref_id == source.id
        )
    ).one()
    source_values, matrix_values = source.model_dump(), matrix.model_dump()
    ref_values, cache_values = ref.model_dump(), normalized.model_dump()
    bindings = []
    for ordinal in range(32):
        identity = {"playerid": ordinal + 100}
        identity_key = _identity_filter_key(identity)
        source_id = uuid.uuid4()
        db_session.add(
            EntityTimeSeriesSourceRef(
                **{
                    **source_values,
                    "id": source_id,
                    "identity_filter": identity,
                    "identity_filter_key": identity_key,
                }
            )
        )
        db_session.flush()
        db_session.add(EntityTimeSeriesSourceCache(**{**matrix_values, "source_ref_id": source_id}))
        refs, caches = [], []
        for prop in range(678):
            ref_id = uuid.uuid4()
            name = f"property_{prop}"
            refs.append(
                {
                    **ref_values,
                    "id": ref_id,
                    "property_name": name,
                    "identity_filter": identity,
                    "identity_filter_key": identity_key,
                }
            )
            caches.extend(
                [
                    {
                        **cache_values,
                        "id": uuid.uuid4(),
                        "property_name": name,
                        "source_ref_id": source_id,
                        "ref_id": None,
                    },
                    {
                        **cache_values,
                        "id": uuid.uuid4(),
                        "property_name": name,
                        "source_ref_id": None,
                        "ref_id": ref_id,
                        "definition_fingerprint": None,
                    },
                ]
            )
        db_session.execute(EntityTimeSeriesPropertyRef.__table__.insert(), refs)
        db_session.execute(EntityTimeSeriesCache.__table__.insert(), caches)
        bindings.append({**binding, "source_id": source_id, "identity_filter": identity})
    db_session.flush()
    args = dict(mapping=mapping, bindings=bindings, check_cancel=lambda: None)
    before = timeline_output_revisions(db_session, **args)
    assert len(set(before)) == 32
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        generation_args = {**args, "cache_fence": proof}
        generation_before = []
        for current in bindings:
            proof.begin_source(db_session, mapping=mapping, binding=current)
            generation_before.append(
                timeline_output_revision(
                    db_session,
                    mapping=mapping,
                    binding=current,
                    check_cancel=lambda: None,
                    cache_fence=proof,
                )
            )
        proof.seal([b["source_id"] for b in bindings])
        assert proof.verify(db_session, mapping=mapping, progress_callback=lambda *_: None) == 32
        assert timeline_output_revisions(db_session, **generation_args) == generation_before
        # One deleted cache must invalidate the generation proof. The standalone
        # metadata digest still identifies exactly the affected source binding.
        db_session.execute(
            text("DELETE FROM entity_timeseries_cache WHERE ref_id=:ref"), {"ref": ref_id}
        )
        after = timeline_output_revisions(db_session, **args)
        assert before[:-1] == after[:-1]
        assert before[-1] != after[-1]
        with pytest.raises(ValueError, match="output changed"):
            proof.verify(db_session, mapping=mapping, progress_callback=lambda *_: None)
