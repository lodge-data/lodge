"""Integration tests for the compute_ms hook.

When ``settings.metering_enabled=True`` every TransformUsageEvent
write also emits a ``compute_ms`` row into the
``usage_events`` stream — same SAVEPOINT-isolation pattern as the
LLM-token hook.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session, select

import backend.modules.transforms.metering as transforms_metering
from backend.api.deps import set_session_factory
from backend.config import settings
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.models.transforms.usage_events import TransformUsageEvent
from backend.models.usage.events import UsageEvent
from backend.modules.metering import METRIC_COMPUTE_MS

pytestmark = pytest.mark.integration


@contextmanager
def _metering_on() -> Iterator[None]:
    prior = settings.metering_enabled
    settings.metering_enabled = True
    try:
        yield
    finally:
        settings.metering_enabled = prior


def _seed_transform(
    session: Session,
    project: Project,
    *,
    kind: str = "sql",
    source_code: str = "SELECT 1",
) -> Transform:
    t = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=f"t-{uuid.uuid4().hex[:6]}",
        kind=kind,
        source_code=source_code,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _compute_events(session: Session) -> list[UsageEvent]:
    return list(session.scalars(select(UsageEvent).where(UsageEvent.metric == METRIC_COMPUTE_MS)))


def _transform_events(session: Session) -> list[TransformUsageEvent]:
    return list(session.scalars(select(TransformUsageEvent)))


class TestEmitsAlongsideTransformUsageEvent:
    def test_in_session_helper_emits_compute_event(
        self, db_session: Session, project: Project
    ) -> None:
        # ``record_usage_event`` (caller-owns-tx) writes a
        # TransformUsageEvent + a unified compute_ms event in
        # the same transaction.
        t = _seed_transform(db_session, project)
        with _metering_on():
            transforms_metering.record_usage_event(
                db_session,
                transform=t,
                kind="sql",
                outcome="success",
                duration_ms=425,
            )
            db_session.commit()

        # Primary cost record landed.
        assert len(_transform_events(db_session)) == 1
        # Unified metering event landed.
        events = _compute_events(db_session)
        assert len(events) == 1
        ev = events[0]
        assert ev.metric == METRIC_COMPUTE_MS
        assert ev.quantity == 425
        # Project + tenant scope inherited from the Transform.
        assert ev.project_id == project.id
        # Details carry attribution metadata.
        assert ev.details is not None
        assert ev.details["transform_id"] == str(t.id)
        assert ev.details["kind"] == "sql"
        assert ev.details["outcome"] == "success"

    def test_isolated_helper_emits_compute_event(
        self, db_session: Session, project: Project
    ) -> None:
        # ``record_usage_event_isolated`` opens a fresh session via
        # the factory — bind the test session as that factory so
        # the isolated path lands in the same DB the test reads.
        t = _seed_transform(db_session, project)

        class _NoopWrap:
            def __enter__(self_inner) -> Session:
                return db_session

            def __exit__(self_inner, *_args: object) -> None:
                return None

        set_session_factory(lambda: _NoopWrap())  # type: ignore[arg-type,return-value]
        transforms_metering.set_session_factory(lambda: _NoopWrap())  # type: ignore[arg-type]

        with _metering_on():
            transforms_metering.record_usage_event_isolated(
                transform_id=t.id,
                project_id=project.id,
                tenant_id=t.tenant_id,
                kind="python",
                outcome="error",
                duration_ms=12000,
            )

        assert len(_transform_events(db_session)) == 1
        events = _compute_events(db_session)
        assert len(events) == 1
        assert events[0].quantity == 12000
        assert events[0].details is not None
        assert events[0].details["kind"] == "python"
        assert events[0].details["outcome"] == "error"


class TestZeroDurationRecorded:
    def test_zero_duration_lands_a_row(self, db_session: Session, project: Project) -> None:
        # Distinct from the LLM-token hook's token-skip semantics: a
        # zero-duration transform run still HAPPENED. Recording 0
        # gives count(*) the right value for "how many runs"; SUM
        # is unchanged either way.
        t = _seed_transform(db_session, project)
        with _metering_on():
            transforms_metering.record_usage_event(
                db_session,
                transform=t,
                kind="sql",
                outcome="success",
                duration_ms=0,
            )
            db_session.commit()
        events = _compute_events(db_session)
        assert len(events) == 1
        assert events[0].quantity == 0


class TestNegativeDurationRefused:
    def test_negative_duration_emits_no_metering_row(
        self, db_session: Session, project: Project
    ) -> None:
        # Defensive: a negative duration would mean clock-skew or
        # an executor regression. Refusing protects against silent
        # under-billing via SUM dropping.
        # NOTE: the TransformUsageEvent CHECK constraint also
        # rejects ``duration_ms < 0`` at the DB layer, so we
        # invoke the helper directly with a session that side-
        # steps the check via raw SQL would be needed to actually
        # trigger this in production. The unit test asserts the
        # helper itself refuses cleanly when called with a
        # negative value, isolated from the CHECK.
        t = _seed_transform(db_session, project)
        with _metering_on():
            # Call _emit_compute_metering directly with negative
            # duration to bypass the CHECK + isolate the guard.
            transforms_metering._emit_compute_metering(
                db_session,
                tenant_id=None,
                project_id=project.id,
                transform_id=t.id,
                kind="sql",
                outcome="success",
                duration_ms=-5,
            )
        # No metering event landed.
        assert _compute_events(db_session) == []


class TestDisabledByDefault:
    def test_no_metering_event_when_metering_disabled(
        self, db_session: Session, project: Project
    ) -> None:
        # Default settings: TransformUsageEvent writes still land
        # (existing behavior); compute_ms hook is silent.
        t = _seed_transform(db_session, project)
        transforms_metering.record_usage_event(
            db_session,
            transform=t,
            kind="sql",
            outcome="success",
            duration_ms=100,
        )
        db_session.commit()
        assert len(_transform_events(db_session)) == 1
        assert _compute_events(db_session) == []


class TestFailureIsolation:
    def test_metering_failure_preserves_primary_row(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # If the metering record_usage call raises, the SAVEPOINT
        # rollback drops the metering row but keeps the primary
        # TransformUsageEvent row.
        import backend.modules.metering.service as metering_service

        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("simulated metering failure")

        monkeypatch.setattr(metering_service, "record_usage", boom)
        import backend.modules.metering as metering_pkg

        monkeypatch.setattr(metering_pkg, "record_usage", boom)

        t = _seed_transform(db_session, project)
        with _metering_on():
            transforms_metering.record_usage_event(
                db_session,
                transform=t,
                kind="sql",
                outcome="success",
                duration_ms=50,
            )
            db_session.commit()

        # Primary cost record preserved.
        assert len(_transform_events(db_session)) == 1
        # Metering event suppressed.
        assert _compute_events(db_session) == []


class TestQuantitySemantics:
    def test_quantity_is_duration_ms_not_cost(self, db_session: Session, project: Project) -> None:
        # ``quantity`` is the wall-clock duration in ms, NOT a dollar
        # cost. Downstream dashboards convert to cost via
        # operator-configured per-second pricing; the foundation stream
        # stays in primitive units.
        t = _seed_transform(db_session, project)
        with _metering_on():
            transforms_metering.record_usage_event(
                db_session,
                transform=t,
                kind="sql",
                outcome="success",
                duration_ms=12_345,
            )
            db_session.commit()
        events = _compute_events(db_session)
        assert events[0].quantity == 12_345
