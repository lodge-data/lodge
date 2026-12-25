"""Real approval, publication and read-time revocation on the runtime role."""

import os
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.aggregate_jobs import enqueue_approval, enqueue_release
from backend.modules.permissions.data_access.aggregate_publication import read_result
from backend.modules.permissions.data_access.aggregate_rules import AggregateReleaseDefinition
from backend.modules.permissions.data_access.aggregate_store import (
    disclosure_policy,
    save_benchmark,
)
from backend.modules.permissions.data_access.authority import Actor
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_aggregates as worker
from backend.workers import access_context

pytestmark = pytest.mark.integration


@pytest.fixture
def benchmark(owner_engine, engine, access_fixture, monkeypatch):
    f = access_fixture
    actor_id = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        session.execute(text("UPDATE users SET is_admin=true WHERE id=:id"), {"id": actor_id})
        sources = []
        for index in range(3):
            source = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="person",
                canonical_name=f"Person {index}",
                properties={"person": f"p{index}", "score": 10 * (index + 1)},
            )
            session.add(source)
            session.flush()
            sources.append(source.id)
        definition = AggregateReleaseDefinition.model_validate(
            {
                "sources": [
                    {"kind": "entity", "id": str(source), "properties": ["person", "score"]}
                    for source in sources
                ],
                "metric": {"operation": "avg", "property": "score"},
                "protectedunit": {"property": "person"},
                "cohort": {"unit_ids": ["p0", "p1", "p2"]},
                "resultaudience": {},
                "privacy": {
                    "min_distinct_units": 2,
                    "max_dominance": 1,
                    "min_changed_units": 2,
                    "value_bounds": [0, 100],
                    "disclosurepolicy": str(disclosure_policy(session, f.project)),
                },
            }
        )
        saved = save_benchmark(
            session,
            f.project,
            Actor(actor_id, administrator=True),
            name="Average",
            definition=definition,
        )
        rule = saved["id"]
        session.commit()
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(worker, "get_session", lambda: Session(owner_engine))
    monkeypatch.setattr(worker, "progress_session", lambda: Session(owner_engine))
    yield f, actor_id, rule, sources
    # Production project deletion owns the cascades and immutable-history guard.
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM projects WHERE id=:p"), {"p": f.project})


@contextmanager
def system_scope():
    with principal_scope(None):
        with access_context.scheduler_access_scope():
            yield


def run_job(owner_engine, benchmark, kind, version=1):
    f, actor, rule, _sources = benchmark
    with Session(owner_engine) as session:
        enqueue = enqueue_approval if kind == "approve" else enqueue_release
        job = enqueue(session, f.project, rule, version, actor)
        identifier = job.id
        session.commit()
    with system_scope():
        worker.execute_aggregate_job(identifier)
    with owner_engine.connect() as connection:
        row = connection.execute(
            text("SELECT status,error_text FROM access_aggregate_jobs WHERE id=:id"),
            {"id": identifier},
        ).one()
        assert row.status == "succeeded", row.error_text
    return identifier


def test_worker_approval_release_and_source_revocation(owner_engine, engine, benchmark):
    f, _actor, rule, sources = benchmark
    run_job(owner_engine, benchmark, "approve")
    released = run_job(owner_engine, benchmark, "release")
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        result = read_result(session, f.project, rule)
        assert result is not None
        assert result["id"] == released
        assert result["result"]["cells"] == [{"group": [], "value": "20"}]
        assert "unit_values" not in str(result)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE entities SET properties=jsonb_set(properties::jsonb,'{score}','99') "
                "WHERE id=:id"
            ),
            {"id": sources[0]},
        )
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        assert read_result(session, f.project, rule) is None


def test_deactivating_approver_hides_existing_result_immediately(owner_engine, engine, benchmark):
    f, actor, rule, _sources = benchmark
    run_job(owner_engine, benchmark, "approve")
    run_job(owner_engine, benchmark, "release")
    with owner_engine.begin() as connection:
        connection.execute(text("UPDATE users SET is_active=false WHERE id=:id"), {"id": actor})
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        assert read_result(session, f.project, rule) is None


def test_cancellation_during_scan_publishes_no_approval(owner_engine, benchmark, monkeypatch):
    f, actor, rule, _sources = benchmark
    with Session(owner_engine) as session:
        job = enqueue_approval(session, f.project, rule, 1, actor)
        identifier = job.id
        session.commit()
    real_collect = worker.collect_sources

    def cancelled_scan(session, project, definition, secret, checkpoint):
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE access_aggregate_jobs SET cancel_requested_at=now() WHERE id=:id"),
                {"id": identifier},
            )
        return real_collect(session, project, definition, secret, checkpoint)

    monkeypatch.setattr(worker, "collect_sources", cancelled_scan)
    with system_scope():
        worker.execute_aggregate_job(identifier)
    with owner_engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT status FROM access_aggregate_jobs WHERE id=:id"), {"id": identifier}
            )
            == "cancelled"
        )
        assert (
            connection.scalar(
                text("SELECT approved_at FROM access_aggregate_rule_versions WHERE rule_id=:r"),
                {"r": rule},
            )
            is None
        )
        assert (
            connection.scalar(
                text("SELECT count(*) FROM access_aggregate_releases WHERE rule_id=:r"), {"r": rule}
            )
            == 0
        )


def test_result_audience_revocation_and_private_evidence_boundary(owner_engine, engine, benchmark):
    from sqlalchemy.exc import DBAPIError

    from backend.modules.permissions.data_access.aggregate_store import get_benchmark
    from backend.modules.permissions.data_access.store import replace_principal_grants

    f, actor, rule, _sources = benchmark
    with Session(owner_engine) as session:
        raw = dict(get_benchmark(session, f.project, rule)["definition"])
        raw["resultaudience"] = {
            "scopes": [{"dimension_id": str(f.dimension), "acceptable_keys": [str(f.first)]}]
        }
        save_benchmark(
            session,
            f.project,
            Actor(actor, administrator=True),
            name="Average",
            definition=AggregateReleaseDefinition.model_validate(raw),
            rule_id=rule,
            expected_version=1,
        )
        session.commit()
    run_job(owner_engine, benchmark, "approve", version=2)
    run_job(owner_engine, benchmark, "release", version=2)
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        assert read_result(session, f.project, rule) is None
        with pytest.raises(DBAPIError):
            with session.begin_nested():
                session.execute(text("SELECT * FROM lodge_private.access_aggregate_disclosures"))
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        assert read_result(session, f.project, rule) is not None
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=source
        )
        session.commit()
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        assert read_result(session, f.project, rule) is None


def test_new_aggregate_only_requirement_invalidates_cached_result(owner_engine, engine, benchmark):
    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

    f, _actor, rule, sources = benchmark
    run_job(owner_engine, benchmark, "approve")
    run_job(owner_engine, benchmark, "release")
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.operation_rule_contributions"
                "(project_id,target_kind,target_id,operation,source_kind,source_id,tuple_id) "
                "VALUES (:p,'entity',:id,'aggregate','steward',:source,:tuple)"
            ),
            {"p": f.project, "id": sources[0], "source": uuid.uuid4(), "tuple": requirement},
        )
        session.commit()
    with principal_scope(f.principal), tenant_scope(f.tenant), Session(engine) as session:
        assert read_result(session, f.project, rule) is None


def test_source_revision_race_does_not_approve_stale_scan(owner_engine, benchmark, monkeypatch):
    f, actor, rule, sources = benchmark
    with Session(owner_engine) as session:
        job = enqueue_approval(session, f.project, rule, 1, actor)
        identifier = job.id
        session.commit()
    original = worker.collect_sources

    def changed_after_scan(session, project, definition, secret, checkpoint):
        collected = original(session, project, definition, secret, checkpoint)
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE entities SET canonical_name='Changed source' WHERE id=:id"),
                {"id": sources[0]},
            )
        return collected

    monkeypatch.setattr(worker, "collect_sources", changed_after_scan)
    with system_scope():
        worker.execute_aggregate_job(identifier)
    with owner_engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT status FROM access_aggregate_jobs WHERE id=:id"), {"id": identifier}
            )
            == "failed"
        )
        assert (
            connection.scalar(
                text("SELECT approved_at FROM access_aggregate_rule_versions WHERE rule_id=:r"),
                {"r": rule},
            )
            is None
        )
