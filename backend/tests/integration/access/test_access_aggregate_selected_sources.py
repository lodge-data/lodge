"""Actual worker approval binds private fields and authenticated cohort rows."""

import json
import os
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.permissions.data_access.aggregate_jobs import enqueue_approval
from backend.modules.permissions.data_access.aggregate_publication import read_result
from backend.modules.permissions.data_access.aggregate_rules import AggregateReleaseDefinition
from backend.modules.permissions.data_access.aggregate_sources import _manifest
from backend.modules.permissions.data_access.aggregate_store import (
    disclosure_policy,
    get_benchmark,
    save_benchmark,
)
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.table_row_access import apply_table_row_rule
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_access_aggregate_worker import (
    benchmark as benchmark,
)
from backend.tests.integration.access.test_access_aggregate_worker import run_job, system_scope
from backend.tests.integration.tabular.test_table_destination_rows import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    copied_world as copied_world,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    field_schema as field_schema,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    world as world,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)
from backend.workers import access_aggregates as worker
from backend.workers import access_context

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "kind,field",
    [
        ("entity", "score"),
        ("relationship", "score"),
        ("entity", "context_summary"),
    ],
)
def test_private_selected_property_approval_release_and_immediate_value_revocation(
    owner_engine, engine, benchmark, kind, field
):
    f, actor, rule, sources = benchmark
    version = 1
    with Session(owner_engine) as session:
        if kind == "relationship":
            relationships = []
            for index in range(3):
                relationship = EntityRelationship(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    from_entity_id=sources[index],
                    to_entity_id=sources[(index + 1) % 3],
                    relationship_type="review",
                    properties={"person": f"p{index}", "score": (index + 1) * 10},
                )
                session.add(relationship)
                session.flush()
                relationships.append(relationship.id)
            sources = relationships
            definition = dict(get_benchmark(session, f.project, rule)["definition"])
            definition["sources"] = [
                {"kind": kind, "id": str(source), "properties": ["person", "score"]}
                for source in sources
            ]
            save_benchmark(
                session,
                f.project,
                Actor(actor, administrator=True),
                name="Average",
                definition=AggregateReleaseDefinition.model_validate(definition),
                rule_id=rule,
                expected_version=1,
            )
            version = 2
        elif field == "context_summary":
            for index, source in enumerate(sources):
                session.execute(
                    text(
                        "UPDATE entities SET properties=properties::jsonb-'score',"
                        "context_summary=:value WHERE id=:id"
                    ),
                    {"id": source, "value": str((index + 1) * 10)},
                )
            definition = dict(get_benchmark(session, f.project, rule)["definition"])
            definition["sources"] = [
                {"kind": kind, "id": str(source), "properties": ["person", field]}
                for source in sources
            ]
            definition["metric"]["property"] = field
            save_benchmark(
                session,
                f.project,
                Actor(actor, administrator=True),
                name="Average",
                definition=AggregateReleaseDefinition.model_validate(definition),
                rule_id=rule,
                expected_version=1,
            )
            version = 2
        required = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        for source in sources:
            session.execute(
                text(
                    "SELECT lodge_private.set_access_field_contribution(:p,'lineage',:s,"
                    ":kind,:s,:field,:tuple)"
                ),
                {
                    "p": f.project,
                    "s": source,
                    "kind": kind,
                    "tuple": required,
                    "field": "summary_input" if field == "context_summary" else field,
                },
            )
        session.commit()
    approved = run_job(owner_engine, benchmark, "approve", version)
    released = run_job(owner_engine, benchmark, "release", version)
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        result = read_result(session, f.project, rule)
        assert result["id"] == released
        assert result["result"]["cells"] == [{"group": [], "value": "20"}]
        table = "entities" if kind == "entity" else "entity_relationships"
        assert "score" not in session.scalar(
            text(f"SELECT properties FROM {table} WHERE id=:id"), {"id": sources[0]}
        )
    with Session(owner_engine) as session:
        manifests = session.scalar(
            text(
                "SELECT source_manifest FROM lodge_private.access_aggregate_job_evidence "
                "WHERE job_id=:id"
            ),
            {"id": approved},
        )
        for manifest in manifests:
            assert "score" not in manifest["record"]["properties"]
            assert set(manifest["protected_values"][0]) == {
                "property",
                "field",
                "tuple",
                "value_sha256",
            }
        column = "entity_id" if kind == "entity" else "relationship_id"
        before = session.scalar(
            text(f"SELECT to_jsonb(t) FROM {table} t WHERE id=:id"), {"id": sources[0]}
        )
        session.execute(
            text(f"UPDATE entity_restricted_properties SET value='99'::jsonb WHERE {column}=:id"),
            {"id": sources[0]},
        )
        session.commit()
        assert (
            session.scalar(
                text(f"SELECT to_jsonb(t) FROM {table} t WHERE id=:id"), {"id": sources[0]}
            )
            == before
        )
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        assert read_result(session, f.project, rule) is None


def _table_benchmark(w, monkeypatch, *, apply=True):
    actor = uuid.UUID(w.f.principal.principal_id)
    with system(monkeypatch), Session(w.owner_engine) as session:
        third = uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO access_keys(id,project_id,tenant_id,dimension_id,value,name) "
                "VALUES(:id,:p,:t,:d,'aggregate-only','Aggregate only')"
            ),
            {"id": third, "p": w.f.project, "t": w.f.tenant, "d": w.f.dimension},
        )
        session.commit()
        row_rule = save_rule(session, w, key="aggregate-only", name="Aggregate population")
        session.execute(
            text(
                "UPDATE access_rules SET definition=jsonb_set(definition,'{operations}',"
                "'[\"aggregate\"]'::jsonb) WHERE id=:id"
            ),
            {"id": row_rule.id},
        )
        session.commit()
        if apply:
            from backend.modules.permissions.data_access.rule_store import get_rule

            row_rule = get_rule(session, w.f.project, row_rule.id)
            apply_table_row_rule(session, w.f.project, row_rule, _progress(w, session))
            complete_rule(session, row_rule)
        definition = AggregateReleaseDefinition.model_validate(
            {
                "sources": [
                    {"kind": "datatable", "id": str(w.table_id), "properties": ["id", "score"]}
                ],
                "metric": {"operation": "avg", "property": "score"},
                "protectedunit": {"property": "id"},
                "cohort": {"unit_ids": list(range(10))},
                "resultaudience": {},
                "privacy": {
                    "min_distinct_units": 2,
                    "max_dominance": 1,
                    "min_changed_units": 2,
                    "value_bounds": [0, 100],
                    "disclosurepolicy": str(disclosure_policy(session, w.f.project)),
                },
            }
        )
        saved = save_benchmark(
            session,
            w.f.project,
            Actor(actor, administrator=True),
            name="Table average",
            definition=definition,
        )
        session.commit()
        rule = saved["id"]
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(worker, "get_session", lambda: Session(w.owner_engine))
    monkeypatch.setattr(worker, "progress_session", lambda: Session(w.owner_engine))
    return (w.f, actor, rule, [w.table_id]), third


def test_owner_cohort_scan_preserves_aggregate_only_row_tuples(copied_world, monkeypatch):
    w = copied_world
    benchmark, third = _table_benchmark(w, monkeypatch)
    approved = run_job(w.owner_engine, benchmark, "approve")
    released = run_job(w.owner_engine, benchmark, "release")
    with Session(w.owner_engine) as session:
        evidence = session.scalar(
            text(
                "SELECT source_evidence FROM lodge_private.access_aggregate_job_evidence "
                "WHERE job_id=:id"
            ),
            {"id": approved},
        )
        tuples = session.scalars(
            text("SELECT scope_requirements FROM access_tuples WHERE id=ANY(:ids)"),
            {"ids": [uuid.UUID(value) for value in evidence[0]["tuple_ids"]]},
        ).all()
        assert any(str(third) in clause["acceptable_keys"] for item in tuples for clause in item)
    with w.as_viewer() as viewer:
        result = read_result(viewer.session, w.f.project, benchmark[2])
        assert result["id"] == released
        assert result["result"]["cells"] == [{"group": [], "value": "45.0"}]
    with Session(w.owner_engine) as session:
        session.execute(
            text("DELETE FROM lodge_private.table_row_rule_targets WHERE table_id=:id"),
            {"id": w.table_id},
        )
        session.commit()
    with w.as_viewer() as viewer:
        assert read_result(viewer.session, w.f.project, benchmark[2]) is None


@pytest.mark.parametrize("reason", ["pending", "changed_row", "missing_certificate"])
def test_actual_worker_refuses_incomplete_or_changed_cohort(copied_world, monkeypatch, reason):
    w = copied_world
    benchmark, _third = _table_benchmark(w, monkeypatch, apply=reason != "pending")
    if reason == "missing_certificate":
        with Session(w.owner_engine) as session:
            session.execute(
                text("DELETE FROM lodge_private.table_row_rule_targets WHERE table_id=:id"),
                {"id": w.table_id},
            )
            session.commit()
    if reason == "changed_row":
        import pyarrow as pa

        from backend.core.tables.duckdb.arrow_stream import DataTableArrowStream

        original = DataTableArrowStream.iter_batches

        def changed(self, **kwargs):
            for batch in original(self, **kwargs):
                yield batch.set_column(
                    batch.column_names.index("score"), "score", pa.array([999] * batch.num_rows)
                )

        monkeypatch.setattr(DataTableArrowStream, "iter_batches", changed)
    f, actor, rule, _sources = benchmark
    with Session(w.owner_engine) as session:
        job = enqueue_approval(session, f.project, rule, 1, actor)
        job_id = job.id
        session.commit()
    with system_scope():
        worker.execute_aggregate_job(job_id)
    with Session(w.owner_engine) as session:
        status, error = session.execute(
            text("SELECT status,error_text FROM access_aggregate_jobs WHERE id=:id"), {"id": job_id}
        ).one()
        assert status == "failed"
        assert "999" not in error
        assert (
            session.scalar(
                text("SELECT approved_at FROM access_aggregate_rule_versions WHERE rule_id=:id"),
                {"id": rule},
            )
            is None
        )


def test_private_value_changed_after_scan_never_gets_approved(owner_engine, benchmark, monkeypatch):
    f, actor, rule, sources = benchmark
    with Session(owner_engine) as session:
        required = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        for source in sources:
            session.execute(
                text(
                    "SELECT lodge_private.set_access_field_contribution(:p,'direct',:s,"
                    "'entity',:s,'score',:t)"
                ),
                {"p": f.project, "s": source, "t": required},
            )
        job = enqueue_approval(session, f.project, rule, 1, actor)
        job_id = job.id
        session.commit()
    real_collect = worker.collect_sources

    def changed(session, project, definition, secret, checkpoint):
        collected = real_collect(session, project, definition, secret, checkpoint)
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE entity_restricted_properties SET value='99' WHERE entity_id=:id"),
                {"id": sources[0]},
            )
        return collected

    monkeypatch.setattr(worker, "collect_sources", changed)
    with system_scope():
        worker.execute_aggregate_job(job_id)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT status FROM access_aggregate_jobs WHERE id=:id"), {"id": job_id}
            )
            == "failed"
        )
        assert (
            session.scalar(
                text("SELECT approved_at FROM access_aggregate_rule_versions WHERE rule_id=:id"),
                {"id": rule},
            )
            is None
        )


@pytest.mark.parametrize("column", ["Straße", "İ"])
def test_table_source_manifest_uses_database_unicode_column_keys(
    world, monkeypatch, field_schema, column
):
    import pandas as pd

    from backend.core.tables.duckdb import read_datatable_arrow
    from backend.core.tables.transactions import commit_snapshot
    from backend.models.tables.data_tables import DataTable
    from backend.modules.assets.types import AssetKind

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        rows = read_datatable_arrow(session, table)
        rows = rows.rename_columns(
            [column if name == "score" else name for name in rows.column_names]
        )
        schema = [
            {**item, "name": column if item["name"] == "score" else item["name"]}
            for item in table.columns
        ]
        commit_snapshot(
            session,
            datatable_id=table.id,
            df=rows.to_pandas(types_mapper=pd.ArrowDtype),
            schema_snapshot=schema,
            idempotency_key="unicode-benchmark-evidence",
        )
        required = intern_requirements(
            session,
            w.f.project,
            AccessRequirements(
                frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.first}))})
            ),
        )
        session.execute(
            text(
                "SELECT lodge_private.set_access_field_contribution(:p,'direct',:id,"
                "'datatable',:id,:column,:t)"
            ),
            {"p": w.f.project, "id": table.id, "column": column, "t": required},
        )
        session.commit()
        manifest = _manifest(
            session,
            w.f.project,
            SimpleNamespace(kind=AssetKind.DATATABLE, id=table.id, properties=(column,)),
            lock=False,
        )
        normalized = session.scalar(text("SELECT lower(:name)"), {"name": column})
        assert manifest["operation_properties"] == [normalized]
        assert {"field": normalized, "tuple": str(required)} in manifest["field_requirements"]
        assert session.scalar(
            text("SELECT lodge_private.aggregate_manifest_current(:p,CAST(:manifest AS jsonb))"),
            {"p": w.f.project, "manifest": json.dumps([manifest])},
        )
