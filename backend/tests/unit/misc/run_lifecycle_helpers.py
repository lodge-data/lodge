"""A probe run table and run kind for exercising the shared lifecycle.

The shared module is deliberately subsystem-agnostic, so it is tested against
a table that exists only for the tests. That keeps these tests honest in both
directions: nothing here can pass because a subsystem happens to behave, and a
subsystem adopting the contract cannot break these tests by changing its own
status literals.

The probe table carries ``project_branch_id`` and no ``project_id``: branch
scoping is what the sweep has to get right, and the branch read filter,
write guard and bulk-DML guard all key on that one column.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any, Optional

import pytest
from sqlalchemy import Column, Index, Text, text
from sqlmodel import Field, Session, SQLModel

from backend.core.runtime.contract import (
    RunKind,
    RunLeaseMixin,
    RunStatusVocabulary,
    active_status_predicate,
    run_lease_activity_index,
)
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin, utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

PROBE_TABLE = "runtime_lifecycle_probe_runs"

PROBE_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("completed", "failed", "cancelled"),
)


class RuntimeLifecycleProbeRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    RunLeaseMixin,
    SQLModel,
    table=True,
):
    """A minimal adopter: mixin plus the subsystem's own domain columns."""

    __tablename__ = PROBE_TABLE
    __table_args__ = (
        run_lease_activity_index(PROBE_TABLE, PROBE_STATUSES),
        # The single-flight shape every adopter has: at most one active run
        # per subject. Built from the shared active-status predicate so a new
        # phase literal cannot be forgotten here, and namespaced by branch
        # like every other branch-scoped unique key in the schema.
        Index(
            "uq_runtime_lifecycle_probe_active_subject",
            "subject",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text(active_status_predicate("status", PROBE_STATUSES)),
        ),
        {"info": {"test_only": True}},
    )

    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        ondelete="CASCADE",
        index=True,
    )
    subject: str = Field(max_length=64)
    status: str = Field(default="queued", max_length=32)
    stage: str = Field(default="queued", max_length=64)
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    completed_at: Optional[datetime] = Field(default=None)
    cancel_requested_at: Optional[datetime] = Field(default=None)
    #: For exercising ``RunKind.progress_baseline_field``: a spare column a
    #: test can declare as the kind's progress baseline, the way Main
    #: compaction declares ``work_units_done_at_start``.
    carried_over: Optional[int] = Field(default=None)


#: Every dispatch the sweep made, so a test can assert on the ONE number that
#: matters for invariant R1: how many workers were put on this run.
DISPATCHES: list[dict[str, Any]] = []


def record_dispatch(**kwargs: Any) -> None:
    DISPATCHES.append(kwargs)


@pytest.fixture
def dispatches() -> Iterator[list[dict[str, Any]]]:
    """The dispatch log, empty at the start of every test."""

    DISPATCHES.clear()
    yield DISPATCHES
    DISPATCHES.clear()


@pytest.fixture
def register_probe_kind() -> Iterator[Callable[..., RunKind]]:
    """Build probe kinds through the legacy fixture name used by tests."""

    def _register(**overrides: Any) -> RunKind:
        return probe_run_kind(**overrides)

    yield _register


@pytest.fixture
def probe_branch(db_session: Session, project: Project) -> ProjectBranch:
    """A branch to create branch-scoped probe runs inside."""

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"probe-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def probe_run_kind(**overrides: Any) -> RunKind:
    """Build a probe kind with timings a test can move around."""

    defaults: dict[str, Any] = {
        "name": "runtime_probe",
        "model": RuntimeLifecycleProbeRun,
        "statuses": PROBE_STATUSES,
        "work_unit": "row",
        "lease_ttl": timedelta(minutes=5),
        "heartbeat_interval": timedelta(seconds=60),
        "reclaim_grace": timedelta(minutes=5),
        "stall_after": timedelta(minutes=10),
        "queued_stall_after": timedelta(minutes=5),
        "max_duration": timedelta(hours=1),
        "max_attempts": 5,
        "statement_timeout": timedelta(minutes=10),
        "lock_timeout": timedelta(seconds=10),
        "dispatch": record_dispatch,
    }
    defaults.update(overrides)
    return RunKind(**defaults)


def make_probe_run(
    session: Session,
    *,
    subject: str = "probe",
    project_branch_id: uuid.UUID | None = None,
    status: str = "queued",
    created_at: datetime | None = None,
    deadline_at: datetime | None = None,
    **fields: Any,
) -> RuntimeLifecycleProbeRun:
    """Insert one probe run. Callers create branch rows inside branch scope."""

    run = RuntimeLifecycleProbeRun(
        subject=subject,
        project_branch_id=project_branch_id,
        status=status,
        deadline_at=deadline_at,
        **fields,
    )
    if created_at is not None:
        run.created_at = created_at
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def backdate(
    session: Session,
    run: RuntimeLifecycleProbeRun,
    **columns: Any,
) -> RuntimeLifecycleProbeRun:
    """Move a run's clocks into the past.

    Tests age rows rather than injecting a fake clock, so they exercise the
    same predicates production runs against real timestamps.
    """

    for name, value in columns.items():
        setattr(run, name, value)
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def ago(**delta: float) -> datetime:
    return utcnow() - timedelta(**delta)


__all__ = [
    "DISPATCHES",
    "PROBE_STATUSES",
    "PROBE_TABLE",
    "RuntimeLifecycleProbeRun",
    "ago",
    "backdate",
    "dispatches",
    "make_probe_run",
    "probe_branch",
    "probe_run_kind",
    "record_dispatch",
    "register_probe_kind",
]
