"""Real governance jobs avoid lock inversion and retry busy classification inputs."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access import governance_rules
from backend.modules.permissions.data_access import governance_worker as worker
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.work import cancel, claim, enqueue_rule_change
from backend.tests.integration.access.test_access_rules_engine import _actor
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _setup(owner_engine, f, monkeypatch, kind):
    with system(monkeypatch), Session(owner_engine) as session:
        entity = Entity(
            tenant_id=f.tenant,
            project_id=f.project,
            entity_type="person",
            canonical_name="Busy classification input",
            properties={"team": "first"},
        )
        session.add(entity)
        session.flush()
        rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Governed field",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": ["entity"], "entity_types": ["person"]},
                    "properties": ["team"],
                    "scopes": [
                        {
                            "dimension_id": str(f.dimension),
                            "values": {"source": "constant", "values": ["first"]},
                        }
                    ],
                }
            ),
        )
        identifier = entity.id
        session.commit()
    with system(monkeypatch):
        worker.drain(lambda: Session(owner_engine))
    with system(monkeypatch), Session(owner_engine) as session:
        if kind == "record":
            session.execute(
                text("SELECT lodge_private.enqueue_record(:t,:p,'entity',CAST(:id AS text))"),
                {"t": f.tenant, "p": f.project, "id": identifier},
            )
            job = session.scalar(
                text(
                    "SELECT id FROM access_work WHERE project_id=:p AND kind='record' "
                    "AND target_id=:target AND status='queued'"
                ),
                {"p": f.project, "target": str(identifier)},
            )
        else:
            job = enqueue_rule_change(
                session, f.project, rule.id, "rule_apply", None, "classification"
            )
        assert job is not None
        session.commit()
    return identifier, job


def _factory(owner_engine, tag, timeout="750ms"):
    def open_session():
        session = Session(owner_engine)
        session.execute(text("SELECT set_config('application_name',:tag,false)"), {"tag": tag})
        session.execute(
            text("SELECT set_config('statement_timeout',:timeout,true)"), {"timeout": timeout}
        )
        return session

    return open_session


def _effects(connection, project):
    return connection.execute(
        text(
            "SELECT target_kind,instance_id,operation,property_name,tuple_id "
            "FROM lodge_private.classification_instance_effects WHERE project_id=:p "
            "ORDER BY target_kind,instance_id,operation,property_name"
        ),
        {"p": project},
    ).all()


@pytest.mark.parametrize(
    ("kind", "locked"), [("record", "entity"), ("rule_apply", "entity"), ("rule_apply", "rule")]
)
def test_actual_job_retries_locked_source_without_partial_classification(
    owner_engine, access_fixture, monkeypatch, kind, locked
):
    f = access_fixture
    identifier, job = _setup(owner_engine, f, monkeypatch, kind)
    errors = []
    name = "process_records" if kind == "record" else "apply_rule"
    original = getattr(worker, name)

    def capture(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except DBAPIError as error:
            errors.append(error.orig.pgcode)
            raise

    monkeypatch.setattr(worker, name, capture)
    with owner_engine.connect() as writer:
        statement = (
            "SELECT id FROM entities WHERE id=:id FOR UPDATE"
            if locked == "entity"
            else "SELECT id FROM access_rules WHERE id="
            "(SELECT rule_id FROM access_work WHERE id=:id) FOR UPDATE"
        )
        writer.execute(text(statement), {"id": identifier if locked == "entity" else job})
        before = _effects(writer, f.project)
        assert before
        with system(monkeypatch):
            assert worker.drain(_factory(owner_engine, "busy-source"), max_batches=1) >= 1
        assert errors == ["55P03"]
        with owner_engine.connect() as observer:
            assert _effects(observer, f.project) == before
            assert (
                observer.scalar(text("SELECT status FROM access_work WHERE id=:id"), {"id": job})
                == "running"
            )
            assert observer.execute(
                text("SELECT attempts,retry_attempt_base FROM access_work WHERE id=:id"),
                {"id": job},
            ).one() == (1, 1)
        with system(monkeypatch):
            assert worker.drain(_factory(owner_engine, "busy-source"), max_batches=10) == 0
        assert errors == ["55P03"], "Contention must not burn retries in a tight loop"
        writer.rollback()
    with owner_engine.begin() as clock:
        clock.execute(
            text(
                "UPDATE access_work SET lease_until=clock_timestamp()-interval '1 second' "
                "WHERE id=:id"
            ),
            {"id": job},
        )
    with system(monkeypatch):
        worker.drain(lambda: Session(owner_engine))
    with owner_engine.connect() as observer:
        assert observer.scalar(
            text("SELECT status FROM access_work WHERE id=:id"), {"id": job}
        ) == (None if kind == "record" else "succeeded")
        assert _effects(observer, f.project) == before


@pytest.mark.parametrize("kind", ["record", "rule_apply"])
def test_actual_job_waits_for_project_before_locking_source(
    owner_engine, access_fixture, monkeypatch, kind
):
    f = access_fixture
    identifier, job = _setup(owner_engine, f, monkeypatch, kind)
    tag = "classification-order-" + uuid.uuid4().hex

    def run():
        with system(monkeypatch):
            return worker.drain(_factory(owner_engine, tag, "4000ms"), max_batches=1)

    with owner_engine.connect() as writer, ThreadPoolExecutor(max_workers=1) as pool:
        writer.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
            {"p": f.project},
        )
        future = pool.submit(run)
        try:
            deadline = time.monotonic() + 2
            waiting = False
            while time.monotonic() < deadline:
                with owner_engine.connect() as observer:
                    waiting = bool(
                        observer.scalar(
                            text(
                                "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                                "WHERE application_name=:tag AND wait_event='advisory')"
                            ),
                            {"tag": tag},
                        )
                    )
                if waiting:
                    break
                time.sleep(0.01)
            assert waiting, "The actual worker never reached the project lock"
            # A waiting worker must not own the source row needed by this writer.
            assert (
                writer.scalar(
                    text("SELECT id FROM entities WHERE id=:id FOR UPDATE NOWAIT"),
                    {"id": identifier},
                )
                == identifier
            )
        finally:
            writer.rollback()
        assert future.result(timeout=5) >= 1
    with owner_engine.connect() as observer:
        assert observer.scalar(
            text("SELECT status FROM access_work WHERE id=:id"), {"id": job}
        ) == (None if kind == "record" else "succeeded")


def test_cancel_requested_during_contention_does_not_schedule_a_retry(
    owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    identifier, job = _setup(owner_engine, f, monkeypatch, "rule_apply")
    original = worker.apply_rule

    def cancel_on_contention(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except DBAPIError as error:
            assert error.orig.pgcode == "55P03"
            with Session(owner_engine) as control:
                assert cancel(control, f.project, job)
                control.commit()
            raise

    monkeypatch.setattr(worker, "apply_rule", cancel_on_contention)
    with owner_engine.connect() as writer:
        writer.execute(text("SELECT id FROM entities WHERE id=:id FOR UPDATE"), {"id": identifier})
        before = _effects(writer, f.project)
        with system(monkeypatch):
            assert worker.drain(_factory(owner_engine, "cancel-busy-source"), max_batches=1) >= 1
        with owner_engine.connect() as observer:
            assert observer.execute(
                text(
                    "SELECT status,lease_until,finished_at IS NOT NULL,error "
                    "FROM access_work WHERE id=:id"
                ),
                {"id": job},
            ).one() == ("cancelled", None, True, None)
            assert _effects(observer, f.project) == before
        writer.rollback()


def test_stale_rule_job_cannot_withdraw_fields_before_version_check(
    owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    _identifier, job = _setup(owner_engine, f, monkeypatch, "rule_apply")
    with owner_engine.begin() as connection:
        rule_id = connection.scalar(
            text("SELECT rule_id FROM access_work WHERE id=:id"), {"id": job}
        )
        connection.execute(
            text(
                "UPDATE access_rules SET definition=jsonb_set(definition,'{properties}',"
                "'[]'::jsonb),version=version+1 WHERE id=:id"
            ),
            {"id": rule_id},
        )
        before = connection.execute(
            text(
                "SELECT to_jsonb(c) FROM lodge_private.property_rule_contributions c "
                "WHERE project_id=:p ORDER BY target_kind,target_id,property_name,rule_id"
            ),
            {"p": f.project},
        ).all()
        assert before
    original = governance_rules.get_rule

    def changed_after_load(session, project, identifier):
        stored = original(session, project, identifier)
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE access_rules SET definition=jsonb_set(definition,'{properties}',"
                    "'[\"team\"]'::jsonb),version=version+1 WHERE id=:id"
                ),
                {"id": identifier},
            )
        return stored

    monkeypatch.setattr(governance_rules, "get_rule", changed_after_load)
    with system(monkeypatch):
        worker.drain(lambda: Session(owner_engine), max_batches=1)
    with owner_engine.connect() as observer:
        assert (
            observer.scalar(text("SELECT status FROM access_work WHERE id=:id"), {"id": job})
            == "cancelled"
        )
        assert (
            observer.execute(
                text(
                    "SELECT to_jsonb(c) FROM lodge_private.property_rule_contributions c "
                    "WHERE project_id=:p ORDER BY target_kind,target_id,property_name,rule_id"
                ),
                {"p": f.project},
            ).all()
            == before
        )


def test_late_busy_worker_cannot_change_reclaimed_lease(owner_engine, access_fixture, monkeypatch):
    f = access_fixture
    identifier, job = _setup(owner_engine, f, monkeypatch, "rule_apply")
    original = worker.apply_rule
    reclaimed = []

    def reclaim_on_contention(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except DBAPIError as error:
            assert error.orig.pgcode == "55P03"
            with Session(owner_engine) as control:
                control.execute(
                    text(
                        "UPDATE access_work SET lease_until=clock_timestamp()-interval '1 second' "
                        "WHERE id=:id"
                    ),
                    {"id": job},
                )
                control.commit()
                items = claim(control, 1)
                assert len(items) == 1 and items[0].id == job
                assert items[0].attempts == 2
                control.commit()
                reclaimed.append(
                    control.scalar(
                        text("SELECT to_jsonb(w) FROM access_work w WHERE id=:id"),
                        {"id": job},
                    )
                )
            raise

    monkeypatch.setattr(worker, "apply_rule", reclaim_on_contention)
    with owner_engine.connect() as writer:
        writer.execute(text("SELECT id FROM entities WHERE id=:id FOR UPDATE"), {"id": identifier})
        before = _effects(writer, f.project)
        with system(monkeypatch):
            assert worker.drain(_factory(owner_engine, "late-busy-source"), max_batches=1) >= 1
        with owner_engine.connect() as observer:
            assert len(reclaimed) == 1
            assert (
                observer.scalar(
                    text("SELECT to_jsonb(w) FROM access_work w WHERE id=:id"), {"id": job}
                )
                == reclaimed[0]
            )
            assert _effects(observer, f.project) == before
        writer.rollback()
    with owner_engine.begin() as clock:
        clock.execute(
            text(
                "UPDATE access_work SET lease_until=clock_timestamp()-interval '1 second' "
                "WHERE id=:id"
            ),
            {"id": job},
        )
    with system(monkeypatch):
        worker.drain(lambda: Session(owner_engine))
    with owner_engine.connect() as observer:
        assert (
            observer.scalar(text("SELECT status FROM access_work WHERE id=:id"), {"id": job})
            == "succeeded"
        )
