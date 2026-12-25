"""Usage balances stay exact with no shared counter row written per operation."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, event, text
from sqlmodel import Session, select

from backend.models.usage.admissions import UsageAdmission, UsageBalance
from backend.modules.metering.admission import committed_usage, reserve, settle, settle_many
from backend.modules.metering.balances import balance_state, fold_settled_usage, windows
from backend.modules.metering.resources import admit_resources, admit_scoped_resources

pytestmark = pytest.mark.integration
SINCE = datetime(2020, 1, 1, tzinfo=timezone.utc)
TOTAL = datetime.fromisoformat(windows(datetime.now(timezone.utc))["total"])


def _cleanup(engine, tenant_id: uuid.UUID) -> None:
    with Session(engine) as session:
        session.execute(delete(UsageAdmission).where(UsageAdmission.tenant_id == tenant_id))
        session.execute(delete(UsageBalance).where(UsageBalance.scope == str(tenant_id)))
        session.commit()


def _fold_all(session: Session) -> int:
    folded = 0
    while taken := fold_settled_usage(session):
        folded += taken
    return folded


class _BalanceWrites:
    """Counts statements that write ``usage_balances`` on one connection."""

    def __init__(self, session: Session) -> None:
        self.statements: list[str] = []
        self._bind = session.connection()

    def _capture(self, conn, cursor, statement, parameters, context, executemany):
        normalized = " ".join(statement.split()).upper()
        if "USAGE_BALANCES" in normalized and not normalized.startswith("SELECT"):
            self.statements.append(normalized)

    def __enter__(self) -> _BalanceWrites:
        event.listen(self._bind, "before_cursor_execute", self._capture)
        return self

    def __exit__(self, *_exc) -> None:
        event.remove(self._bind, "before_cursor_execute", self._capture)


def test_parallel_requests_lose_no_counts(engine, monkeypatch):
    """Forty concurrent admissions and settlements are exact before and after the fold."""
    from backend.config import settings

    monkeypatch.setattr(settings, "metering_enabled", True)
    monkeypatch.setattr(settings, "default_tenant_resource_limits", None)
    from backend.modules.tenants.service import create_tenant

    with Session(engine) as session:
        suffix = uuid.uuid4().hex[:8]
        tenant_id = create_tenant(session, name=f"Parallel {suffix}", slug=f"parallel-{suffix}").id
        session.commit()

    def request(_: int) -> None:
        with Session(engine) as session:
            rows = admit_resources(
                session,
                tenant_id=tenant_id,
                project_id=None,
                quantities={"api_calls": 1, "egress_bytes": 0},
                operation_id=uuid.uuid4(),
                kind="request",
            )
            session.commit()
            settle_many(
                session,
                [(row.id, row.tenant_id, 1 if row.metric == "api_calls" else 10) for row in rows],
            )
            session.commit()

    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(request, range(40)))
        with Session(engine) as session:
            calls = balance_state(session, tenant_id, "api_calls", "lodge", since=TOTAL)
            assert (calls.pending, calls.active, calls.unfolded) == (0, 0, 40)
            assert committed_usage(
                session, tenant_id=tenant_id, metric="egress_bytes", since=TOTAL
            ) == (400, 0)
            assert _fold_all(session) >= 80
            session.commit()
        with Session(engine) as session:
            calls = balance_state(session, tenant_id, "api_calls", "lodge", since=TOTAL)
            assert calls.unfolded == 0
            assert {period: value["used"] for period, value in calls.windows.items()} == {
                "total": 40,
                "monthly": 40,
                "daily": 40,
                "hourly": 40,
            }
            assert committed_usage(
                session, tenant_id=tenant_id, metric="egress_bytes", since=TOTAL
            ) == (400, 0)
    finally:
        _cleanup(engine, tenant_id)
        with Session(engine) as session:
            session.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": tenant_id})
            session.commit()


def test_fold_starts_a_new_window_and_keeps_admitted_windows_apart(db_session: Session):
    tenant_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    stale = windows(now - timedelta(days=40))
    db_session.add(
        UsageBalance(
            scope=str(tenant_id),
            metric="compute_ms",
            payer="lodge",
            windows={
                period: {"start": stale[period] if period != "total" else start, "used": 7}
                for period, start in windows(now).items()
            }
            | {"other": {"start": "kept", "used": 1}},
        )
    )
    db_session.flush()
    admitted_last_hour = reserve(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=3,
        limit=None,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    admitted_last_hour.started_at = now - timedelta(hours=1, minutes=1)
    db_session.flush()
    settle(db_session, admission_id=admitted_last_hour.id, tenant_id=tenant_id, actual=3)
    assert _fold_all(db_session) >= 1
    row = db_session.exec(
        select(UsageBalance)
        .where(UsageBalance.scope == str(tenant_id))
        .execution_options(populate_existing=True)
    ).one()
    current = windows(datetime.now(timezone.utc))
    admitted = windows(admitted_last_hour.started_at)
    # Old usage survives only in a window that is still current (just "total"
    # here); new usage counts only in windows the operation was admitted in.
    assert row.windows == {
        **{
            period: {
                "start": start,
                "used": (7 if period == "total" else 0) + (3 if admitted[period] == start else 0),
            }
            for period, start in current.items()
        },
        "other": {"start": "kept", "used": 1},
    }
    assert row.windows["total"]["used"] == 10 and row.windows["hourly"]["used"] == 0


def test_unfolded_usage_counts_only_in_windows_it_was_admitted_in(db_session: Session):
    tenant_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    current = windows(now)
    old = reserve(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=5,
        limit=None,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    old.started_at = now - timedelta(hours=1, minutes=1)
    db_session.flush()
    settle(db_session, admission_id=old.id, tenant_id=tenant_id, actual=5)
    hourly = datetime.fromisoformat(current["hourly"])
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=hourly) == (
        0,
        0,
    )
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=TOTAL) == (
        5,
        0,
    )
    _fold_all(db_session)
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=hourly) == (
        0,
        0,
    )
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=TOTAL) == (
        5,
        0,
    )


def test_open_admissions_are_pending_and_active_until_settled(db_session: Session):
    """Uncertain work keeps its reservation; settlement and the fold never double count."""
    tenant_id = uuid.uuid4()
    rows = [
        reserve(
            db_session,
            tenant_id=tenant_id,
            metric="compute_ms",
            quantity=quantity,
            limit=None,
            since=SINCE,
            operation_id=uuid.uuid4(),
        )
        for quantity in (2, 3, 4)
    ]
    state = balance_state(db_session, tenant_id, "compute_ms", "lodge", since=TOTAL)
    assert (state.pending, state.active, state.unfolded) == (9, 3, 0)
    settle(db_session, admission_id=rows[0].id, tenant_id=tenant_id, actual=1)
    settle(db_session, admission_id=rows[1].id, tenant_id=tenant_id, actual=None)
    state = balance_state(db_session, tenant_id, "compute_ms", "lodge", since=TOTAL)
    assert (state.pending, state.active, state.unfolded) == (7, 2, 1)
    assert _fold_all(db_session) >= 1
    # Settling again with the same usage is idempotent and does not unfold it.
    settle(db_session, admission_id=rows[0].id, tenant_id=tenant_id, actual=1)
    db_session.refresh(rows[0])
    assert rows[0].in_balance is True
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=TOTAL) == (
        1,
        7,
    )
    settle(db_session, admission_id=rows[1].id, tenant_id=tenant_id, actual=3)
    settle(db_session, admission_id=rows[2].id, tenant_id=tenant_id, actual=6)
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=TOTAL) == (
        10,
        0,
    )
    _fold_all(db_session)
    state = balance_state(db_session, tenant_id, "compute_ms", "lodge", since=TOTAL)
    assert (state.windows["total"]["used"], state.pending, state.active, state.unfolded) == (
        10,
        0,
        0,
        0,
    )


def test_a_rolled_back_fold_leaves_usage_in_the_tail(db_session: Session):
    tenant_id = uuid.uuid4()
    row = reserve(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=1,
        limit=None,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=4)
    with db_session.begin_nested() as nested:
        assert fold_settled_usage(db_session) >= 1
        nested.rollback()
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=TOTAL) == (
        4,
        0,
    )
    assert _fold_all(db_session) >= 1
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=TOTAL) == (
        4,
        0,
    )


def test_worker_admissions_write_no_balance_row_until_the_fold(
    db_session, monkeypatch, provisioned_tenant
):
    """The hot-row measurement: balance writes per N worker-job admissions.

    Each job admits ``compute_ms`` and ``cpu_ms`` in the deployment and tenant
    scopes and settles them. The previous design upserted a balance row on
    every reservation and every settlement: 8 writes per job. Now admission and
    settlement write none, and one fold writes one row per scope and metric
    that had usage, however many jobs it covers.
    """
    from backend.config import settings

    monkeypatch.setattr(settings, "metering_enabled", True)
    monkeypatch.setattr(settings, "deployment_resource_limits", None)
    monkeypatch.setattr(settings, "default_tenant_resource_limits", None)
    tenant_id = provisioned_tenant.id
    jobs = 50
    with _BalanceWrites(db_session) as admissions:
        for _ in range(jobs):
            rows = admit_scoped_resources(
                db_session,
                tenant_id=tenant_id,
                project_id=None,
                quantities={"compute_ms": 1, "cpu_ms": 0},
                operation_id=uuid.uuid4(),
                kind="job",
            )
            assert len(rows) == 4
            settle_many(
                db_session,
                [(row.id, row.tenant_id, 7 if row.metric == "compute_ms" else 0) for row in rows],
            )
    assert admissions.statements == []
    with _BalanceWrites(db_session) as fold:
        assert _fold_all(db_session) >= 4 * jobs
    # compute_ms in both scopes; cpu_ms settled at zero adds nothing.
    assert len(fold.statements) == 2
    assert all(s.startswith("INSERT INTO USAGE_BALANCES") for s in fold.statements)
    for scope in (None, tenant_id):
        assert (
            committed_usage(db_session, tenant_id=scope, metric="compute_ms", since=TOTAL)[0]
            >= 7 * jobs
        )


def test_concurrency_ceiling_counts_unsettled_jobs(db_session, monkeypatch, provisioned_tenant):
    from backend.config import settings
    from backend.modules.metering.admission import AdmissionRefused

    monkeypatch.setattr(settings, "metering_enabled", True)
    monkeypatch.setattr(settings, "default_tenant_resource_limits", {"max_concurrent_jobs": 2})
    tenant_id = provisioned_tenant.id

    def admit():
        return admit_resources(
            db_session,
            tenant_id=tenant_id,
            project_id=None,
            quantities={"compute_ms": 1},
            operation_id=uuid.uuid4(),
            kind="job",
        )

    first, _second = admit(), admit()
    with pytest.raises(AdmissionRefused, match="concurrency_exhausted"):
        admit()
    settle(db_session, admission_id=first[0].id, tenant_id=tenant_id, actual=5)
    assert len(admit()) == 1


def test_a_row_from_a_skewed_clock_waits_for_its_hour(db_session: Session):
    """A row started in an hour the folder's clock has not reached stays in the tail."""
    tenant_id = uuid.uuid4()
    row = reserve(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=1,
        limit=None,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    row.started_at = datetime.now(timezone.utc) + timedelta(hours=1)
    db_session.flush()
    settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=9)
    _fold_all(db_session)
    db_session.refresh(row)
    assert row.in_balance is False
    assert committed_usage(db_session, tenant_id=tenant_id, metric="compute_ms", since=TOTAL) == (
        9,
        0,
    )
