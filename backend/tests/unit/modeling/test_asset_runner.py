"""Tests for the asset-graph runtime (run_plan)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.asset_graph import (
    PolicyPlan,
    RunContext,
    RunStatus,
    _clear_registry,
    asset,
    build_graph,
    run_plan,
)
from backend.modules.events import publish_and_persist, subscription

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset():
    _clear_registry()
    yield
    _clear_registry()


def _plan(order: tuple[str, ...]) -> PolicyPlan:
    """Tiny PolicyPlan factory — the runner only reads `order`,
    so tests build one without going through evaluate_policies."""
    return PolicyPlan(to_materialize=frozenset(order), decisions=(), order=order)


class TestHappyPath:
    def test_single_asset_succeeds(self, db_session: Session) -> None:
        @asset(key="simple")
        def _simple(*, context: RunContext):
            return 42

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("simple",)))
        assert result.succeeded == 1
        assert result.failed == 0
        assert result.results["simple"] == 42

    def test_upstream_value_injected_into_downstream(self, db_session: Session) -> None:
        @asset(key="raw")
        def _raw(*, context: RunContext):
            return [1, 2, 3]

        @asset(key="doubled", deps=["raw"])
        def _doubled(*, context: RunContext):
            return [x * 2 for x in context.upstream["raw"]]

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("raw", "doubled")))
        assert result.succeeded == 2
        assert result.results["doubled"] == [2, 4, 6]

    def test_context_carries_session_and_now(self, db_session: Session) -> None:
        captured: dict = {}

        @asset(key="probe")
        def _probe(*, context: RunContext):
            captured["session"] = context.session
            captured["now"] = context.now
            return None

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("probe",)))
        assert result.succeeded == 1
        assert captured["session"] is db_session
        assert isinstance(captured["now"], datetime)
        assert captured["now"].tzinfo is not None


class TestFailureIsolation:
    def test_failure_recorded_not_raised(self, db_session: Session) -> None:
        @asset(key="bad")
        def _bad(*, context: RunContext):
            raise RuntimeError("boom")

        @asset(key="good")
        def _good(*, context: RunContext):
            return "ok"

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("bad", "good")))
        assert result.failed == 1
        assert result.succeeded == 1
        bad = next(r for r in result.per_asset if r.key == "bad")
        assert "boom" in (bad.error or "")

    def test_downstream_skipped_when_direct_upstream_fails(self, db_session: Session) -> None:
        @asset(key="parent")
        def _parent(*, context: RunContext):
            raise ValueError("parent broken")

        @asset(key="child", deps=["parent"])
        def _child(*, context: RunContext):
            # Should never be called — the runner must skip it.
            raise AssertionError("child should not run")

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("parent", "child")))
        child = next(r for r in result.per_asset if r.key == "child")
        assert child.status == RunStatus.SKIPPED_UPSTREAM_FAILED
        assert "parent" in (child.error or "")

    def test_transitive_skip_propagates_across_depth(self, db_session: Session) -> None:
        @asset(key="a")
        def _a(*, context: RunContext):
            raise RuntimeError("fail at the root")

        @asset(key="b", deps=["a"])
        def _b(*, context: RunContext):
            raise AssertionError("never")

        @asset(key="c", deps=["b"])
        def _c(*, context: RunContext):
            raise AssertionError("never")

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("a", "b", "c")))
        statuses = {r.key: r.status for r in result.per_asset}
        assert statuses == {
            "a": RunStatus.FAILED,
            "b": RunStatus.SKIPPED_UPSTREAM_FAILED,
            "c": RunStatus.SKIPPED_UPSTREAM_FAILED,
        }

    def test_sibling_of_failed_still_runs(self, db_session: Session) -> None:
        # In a diamond: a → b, a → c, b → d, c → d. If b fails,
        # c should still run (its input is a, not b). d should
        # skip because one of its upstreams (b) failed.
        @asset(key="a")
        def _a(*, context: RunContext):
            return "a"

        @asset(key="b", deps=["a"])
        def _b(*, context: RunContext):
            raise RuntimeError("b broken")

        @asset(key="c", deps=["a"])
        def _c(*, context: RunContext):
            return "c"

        @asset(key="d", deps=["b", "c"])
        def _d(*, context: RunContext):
            raise AssertionError("d should be skipped")

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("a", "b", "c", "d")))
        statuses = {r.key: r.status for r in result.per_asset}
        assert statuses["a"] == RunStatus.SUCCESS
        assert statuses["b"] == RunStatus.FAILED
        assert statuses["c"] == RunStatus.SUCCESS
        assert statuses["d"] == RunStatus.SKIPPED_UPSTREAM_FAILED

    def test_python_failure_rolls_back_flushed_writes_and_keeps_sibling(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        failed_id = uuid.uuid4()
        successful_id = uuid.uuid4()

        def _project(project_id: uuid.UUID, name: str) -> Project:
            return Project(
                id=project_id,
                tenant_id=project.tenant_id,
                name=name,
                owner_id=project.owner_id,
            )

        @asset(key="failed_write")
        def _failed(*, context: RunContext):
            context.session.add(_project(failed_id, "rolled back asset write"))
            context.session.flush()
            raise RuntimeError("after flush")

        @asset(key="successful_write")
        def _successful(*, context: RunContext):
            context.session.add(_project(successful_id, "surviving asset write"))
            context.session.flush()
            return successful_id

        result = run_plan(
            db_session,
            build_graph(),
            _plan(("failed_write", "successful_write")),
        )

        statuses = {row.key: row.status for row in result.per_asset}
        assert statuses == {
            "failed_write": RunStatus.FAILED,
            "successful_write": RunStatus.SUCCESS,
        }
        assert db_session.get(Project, failed_id) is None
        assert db_session.get(Project, successful_id) is not None

    def test_database_error_rolls_back_savepoint_and_session_stays_usable(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        successful_id = uuid.uuid4()

        @asset(key="statement_error")
        def _statement_error(*, context: RunContext):
            context.session.execute(text("SELECT 1 / 0"))

        @asset(key="after_statement_error")
        def _after_statement_error(*, context: RunContext):
            context.session.add(
                Project(
                    id=successful_id,
                    tenant_id=project.tenant_id,
                    name="write after recovered statement error",
                    owner_id=project.owner_id,
                )
            )
            context.session.flush()
            return successful_id

        result = run_plan(
            db_session,
            build_graph(),
            _plan(("statement_error", "after_statement_error")),
        )

        statuses = {row.key: row.status for row in result.per_asset}
        assert statuses == {
            "statement_error": RunStatus.FAILED,
            "after_statement_error": RunStatus.SUCCESS,
        }
        assert db_session.get(Project, successful_id) is not None

    def test_legacy_compute_commit_does_not_break_runner(
        self,
        db_session: Session,
    ) -> None:
        @asset(key="committing_asset")
        def _committing(*, context: RunContext):
            context.session.commit()
            return "committed"

        result = run_plan(
            db_session,
            build_graph(),
            _plan(("committing_asset",)),
        )
        assert result.per_asset[0].status == RunStatus.SUCCESS

    def test_commit_then_failure_only_rolls_back_uncommitted_tail(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        committed_id = uuid.uuid4()
        tail_id = uuid.uuid4()

        @asset(key="checkpoint_then_fail")
        def _checkpoint_then_fail(*, context: RunContext):
            context.session.add(
                Project(
                    id=committed_id,
                    tenant_id=project.tenant_id,
                    name="durable checkpoint",
                    owner_id=project.owner_id,
                )
            )
            context.session.commit()
            context.session.add(
                Project(
                    id=tail_id,
                    tenant_id=project.tenant_id,
                    name="uncommitted tail",
                    owner_id=project.owner_id,
                )
            )
            context.session.flush()
            raise RuntimeError("after durable checkpoint")

        result = run_plan(
            db_session,
            build_graph(),
            _plan(("checkpoint_then_fail",)),
        )
        assert result.per_asset[0].status == RunStatus.FAILED
        assert db_session.get(Project, committed_id) is not None
        assert db_session.get(Project, tail_id) is None

    def test_failed_asset_drops_persisted_event_and_deferred_dispatch(
        self,
        db_session: Session,
    ) -> None:
        event_id = uuid.uuid4()
        received: list[DomainEvent] = []

        @asset(key="failed_event")
        def _failed_event(*, context: RunContext):
            publish_and_persist(
                context.session,
                DomainEvent(
                    id=event_id,
                    verb="document.create",
                    asset_kind="document",
                    asset_id=uuid.uuid4(),
                    payload={"source": "failed asset"},
                ),
            )
            raise RuntimeError("event producer failed")

        with subscription(received.append):
            result = run_plan(
                db_session,
                build_graph(),
                _plan(("failed_event",)),
            )

        assert result.per_asset[0].status == RunStatus.FAILED
        assert db_session.scalars(
            select(DomainEvent).where(DomainEvent.id == event_id)
        ).first() is None
        assert received == []


class TestUpstreamFiltering:
    def test_upstream_not_in_plan_not_injected(self, db_session: Session) -> None:
        # If an upstream was materialized on a PREVIOUS tick but
        # isn't in today's plan.order, the downstream doesn't get
        # its in-memory value (it's not in ``results``). Compute
        # functions must tolerate that missing-key case — they
        # re-read from the DB instead of relying on the pipe.
        @asset(key="upstream_prev_tick")
        def _u(*, context: RunContext):
            return None  # not in this tick's plan

        @asset(key="consumer", deps=["upstream_prev_tick"])
        def _c(*, context: RunContext):
            # upstream isn't in context.upstream — proves the
            # runner doesn't inject what it didn't compute this
            # tick.
            assert "upstream_prev_tick" not in context.upstream
            return "ok"

        graph = build_graph()
        # Only the consumer is scheduled on this tick.
        result = run_plan(db_session, graph, _plan(("consumer",)))
        assert result.succeeded == 1


class TestRunResultAggregation:
    def test_counters_sum_across_statuses(self, db_session: Session) -> None:
        @asset(key="ok1")
        def _o1(*, context: RunContext):
            return None

        @asset(key="ok2")
        def _o2(*, context: RunContext):
            return None

        @asset(key="bad")
        def _b(*, context: RunContext):
            raise RuntimeError("fail")

        @asset(key="child", deps=["bad"])
        def _c(*, context: RunContext):
            return None

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("ok1", "ok2", "bad", "child")))
        assert result.succeeded == 2
        assert result.failed == 1
        assert result.skipped == 1


class TestUpstreamReadOnly:
    def test_compute_cannot_mutate_upstream_dict(self, db_session: Session) -> None:
        # MappingProxyType → compute functions that try to patch
        # their input raise TypeError. Prevents a compute from
        # silently corrupting the runner's accumulator dict.
        @asset(key="raw")
        def _raw(*, context: RunContext):
            return {"n": 1}

        @asset(key="consumer", deps=["raw"])
        def _consumer(*, context: RunContext):
            # This MUST raise TypeError — upstream is read-only.
            context.upstream["raw"] = {"n": 999}  # type: ignore[index]
            return None

        graph = build_graph()
        result = run_plan(db_session, graph, _plan(("raw", "consumer")))
        statuses = {r.key: r.status for r in result.per_asset}
        assert statuses["raw"] == RunStatus.SUCCESS
        # consumer raised TypeError when it tried to mutate — runner
        # caught it and counted as FAILED.
        assert statuses["consumer"] == RunStatus.FAILED


class TestTimestampDefault:
    def test_now_defaults_to_current_utc_when_omitted(self, db_session: Session) -> None:
        captured: dict = {}

        @asset(key="probe")
        def _probe(*, context: RunContext):
            captured["now"] = context.now
            return None

        graph = build_graph()
        before = datetime.now(timezone.utc)
        run_plan(db_session, graph, _plan(("probe",)))
        after = datetime.now(timezone.utc)
        assert before <= captured["now"] <= after
