"""Retry schedule for Azure cost reconciliation: backoff, terminal outcomes, claims."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from typing import Any, Iterator

import pytest

from backend.core.connectors.sources.errors import MAX_RETRY_AFTER_SECONDS, parse_retry_after
from backend.modules.modeling.azure_cost import AzureCostDataError
from backend.modules.modeling.azure_ml import AzureMLRequestError
from backend.modules.modeling.cost_reconciliation import (
    CLAIM_SECONDS,
    CostRetryPolicy,
    CostTarget,
    after_failure,
    after_no_data,
    backoff_seconds,
    is_permanent,
    reconcile_once,
)

POLICY = CostRetryPolicy(
    initial_delay_seconds=86_400,
    poll_seconds=21_600,
    error_retry_seconds=300,
    max_failures=8,
    max_wait_seconds=604_800,
)
ANCHOR = datetime(2026, 10, 1, tzinfo=timezone.utc)
NOW = ANCHOR + timedelta(days=2)


def _throttled(retry_after: float | None = None) -> AzureMLRequestError:
    return AzureMLRequestError(
        "query tagged run cost", 429, "Too many requests", retry_after_seconds=retry_after
    )


def test_backoff_doubles_per_failure_and_caps_at_the_poll_interval() -> None:
    top = [backoff_seconds(failures, None, POLICY, rng=lambda: 1.0) for failures in range(1, 10)]
    assert top == [300, 600, 1_200, 2_400, 4_800, 9_600, 19_200, 21_600, 21_600]


def test_backoff_jitter_stays_within_half_to_full_delay() -> None:
    assert backoff_seconds(3, None, POLICY, rng=lambda: 0.0) == 600
    assert backoff_seconds(3, None, POLICY, rng=lambda: 1.0) == 1_200


def test_backoff_never_retries_before_retry_after() -> None:
    assert backoff_seconds(1, 3_600.0, POLICY, rng=lambda: 0.0) == 3_600


@pytest.mark.parametrize("status_code", [400, 401, 403, 404])
def test_authorization_and_request_rejections_are_permanent(status_code: int) -> None:
    assert is_permanent(AzureMLRequestError("query", status_code, "denied"))


@pytest.mark.parametrize("status_code", [408, 409, 425, 429, 500, 503])
def test_throttling_and_server_errors_are_retryable(status_code: int) -> None:
    assert not is_permanent(AzureMLRequestError("query", status_code, "busy"))


def test_unattributable_data_and_unknown_errors() -> None:
    assert is_permanent(AzureCostDataError("EUR"))
    assert not is_permanent(TimeoutError("network"))


def test_permanent_rejection_ends_as_visible_error() -> None:
    outcome = after_failure(
        {}, AzureMLRequestError("query", 401, "RBACAccessDenied"), now=NOW, policy=POLICY
    )
    assert outcome.status == "error"
    assert outcome.next_attempt_at is None
    assert outcome.state["terminal_reason"] == "permanent_rejection"
    assert outcome.state["error_status_code"] == 401
    assert "RBACAccessDenied" in outcome.state["error"]


def test_throttled_failure_schedules_backoff_honouring_retry_after() -> None:
    outcome = after_failure({}, _throttled(900), now=NOW, policy=POLICY, rng=lambda: 0.0)
    assert outcome.status == "pending"
    assert outcome.next_attempt_at == NOW + timedelta(seconds=900)
    assert outcome.state["consecutive_failures"] == 1


def test_failures_are_bounded() -> None:
    state: dict[str, Any] = {}
    statuses = []
    for _ in range(POLICY.max_failures):
        outcome = after_failure(state, _throttled(), now=NOW, policy=POLICY)
        statuses.append(outcome.status)
        state = outcome.state
    assert statuses == ["pending"] * (POLICY.max_failures - 1) + ["error"]
    assert state["terminal_reason"] == "retries_exhausted"


def test_no_data_resets_failures_and_polls_until_the_window_closes() -> None:
    polling = after_no_data(
        {"consecutive_failures": 3, "error": "429"}, anchor=ANCHOR, now=NOW, policy=POLICY
    )
    assert polling.status == "pending"
    assert polling.next_attempt_at == NOW + timedelta(seconds=POLICY.poll_seconds)
    assert polling.state["consecutive_failures"] == 0
    late = ANCHOR + timedelta(seconds=POLICY.max_wait_seconds)
    closed = after_no_data({}, anchor=ANCHOR, now=late, policy=POLICY)
    assert closed.status == "unattributed"
    assert closed.next_attempt_at is None


def test_retry_after_reads_every_scoped_throttle_header() -> None:
    headers = {
        "Retry-After": "30",
        "x-ms-ratelimit-microsoft.costmanagement-entity-retry-after": "120",
        "x-ms-ratelimit-microsoft.costmanagement-tenant-retry-after": "45",
        "Content-Type": "application/json",
    }
    assert parse_retry_after(headers) == 120.0
    assert parse_retry_after({"Content-Type": "application/json"}) is None
    assert parse_retry_after({"Retry-After": "soon"}) is None


def test_retry_after_accepts_an_http_date_and_drops_past_dates() -> None:
    later = datetime.now(timezone.utc) + timedelta(minutes=10)
    wait = parse_retry_after({"Retry-After": format_datetime(later, usegmt=True)})
    assert wait is not None and 500 < wait <= 600
    earlier = datetime.now(timezone.utc) - timedelta(minutes=10)
    assert parse_retry_after({"Retry-After": format_datetime(earlier, usegmt=True)}) is None


@pytest.mark.parametrize("raw", ["nan", "inf", "-5"])
def test_retry_after_rejects_non_finite_and_negative_waits(raw: str) -> None:
    assert parse_retry_after({"x-ms-ratelimit-foo-retry-after": raw}) is None


def test_retry_after_is_capped() -> None:
    assert parse_retry_after({"x-ms-ratelimit-foo-retry-after": "9e9"}) == MAX_RETRY_AFTER_SECONDS


def test_a_claim_outlives_the_longest_cost_actor() -> None:
    from backend.workers.model_deployment_costs import reconcile_model_deployment_cost
    from backend.workers.model_run_costs import reconcile_model_run_cost

    limits = [
        reconcile_model_run_cost.options["time_limit"],
        reconcile_model_deployment_cost.options["time_limit"],
    ]
    assert CLAIM_SECONDS * 1000 > max(limits)


# --- reconcile_once against an in-memory row ---


@dataclass
class _Row:
    id: uuid.UUID
    anchor: datetime
    cost_reconciliation_status: str = "pending"
    cost_next_attempt_at: datetime | None = None
    state: dict[str, Any] = field(default_factory=dict)
    billed: int | None = None


class _Session:
    def __init__(self, rows: dict[uuid.UUID, _Row]) -> None:
        self.rows = rows

    def get(self, _model: type, row_id: uuid.UUID, **_kwargs: Any) -> _Row | None:
        return self.rows.get(row_id)

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def refresh(self, _row: _Row) -> None: ...

    def add(self, _row: _Row) -> None: ...


@dataclass
class _Harness:
    rows: dict[uuid.UUID, _Row]
    query_result: Any
    queries: int = 0
    clock: datetime = NOW
    #: Runs between the query and the outcome write, to simulate a re-dispatch.
    during_query: Any = None

    @contextmanager
    def session(self) -> Iterator[_Session]:
        yield _Session(self.rows)

    def target(self) -> CostTarget:
        def query(row: _Row, _now: datetime) -> int | None:
            self.queries += 1
            if self.during_query is not None:
                self.during_query(row)
            if isinstance(self.query_result, BaseException):
                raise self.query_result
            return self.query_result

        def apply_billed(_session: Any, row: _Row, cost: int, _now: datetime) -> None:
            row.billed = cost

        return CostTarget(
            label="row",
            model=_Row,
            anchor=lambda row: row.anchor,
            get_state=lambda row: dict(row.state),
            set_state=lambda row, state: setattr(row, "state", state),
            query=query,
            apply_billed=apply_billed,
            record_failure=lambda _session, _row, _exc: None,
        )

    def deliver(self, row_id: uuid.UUID, token: str | None) -> Any:
        return reconcile_once(
            self.target(),
            row_id,
            token,
            session_factory=self.session,
            policy=POLICY,
            now=lambda: self.clock,
            rng=lambda: 0.0,
        )


def _harness(result: Any, **row: Any) -> tuple[_Harness, uuid.UUID]:
    row_id = uuid.uuid4()
    state = {"claim_token": "dispatch"}
    fields = {"state": state, "cost_next_attempt_at": NOW, **row}
    return _Harness({row_id: _Row(id=row_id, anchor=ANCHOR, **fields)}, result), row_id


def test_duplicate_deliveries_of_one_claim_query_once() -> None:
    harness, row_id = _harness(_throttled(retry_after=900))
    outcomes = [harness.deliver(row_id, "dispatch") for _ in range(50)]
    assert harness.queries == 1
    assert [outcome for outcome in outcomes if outcome is not None][0].status == "pending"
    row = harness.rows[row_id]
    assert row.cost_reconciliation_status == "pending"
    assert row.cost_next_attempt_at == NOW + timedelta(seconds=900)
    assert row.state["attempts"] == 1
    assert "claim_token" not in row.state


def test_a_delivery_without_the_current_token_never_queries() -> None:
    harness, row_id = _harness(1)
    assert harness.deliver(row_id, None) is None
    assert harness.deliver(row_id, "someone-else") is None
    assert harness.queries == 0


def test_an_attempt_that_lost_its_claim_cannot_overwrite_the_newer_one() -> None:
    harness, row_id = _harness(_throttled())
    harness.during_query = lambda row: row.state.update(claim_token="redispatched")
    assert harness.deliver(row_id, "dispatch") is None
    row = harness.rows[row_id]
    assert row.state["claim_token"] == "redispatched"
    assert row.cost_reconciliation_status == "pending"
    assert "consecutive_failures" not in row.state


def test_billed_cost_reconciles_and_clears_the_schedule() -> None:
    harness, row_id = _harness(1_250_000)
    outcome = harness.deliver(row_id, "dispatch")
    row = harness.rows[row_id]
    assert outcome.status == "reconciled"
    assert row.billed == 1_250_000
    assert row.cost_next_attempt_at is None


def test_terminal_rows_drop_every_delivery_without_querying() -> None:
    for status in ("error", "reconciled", "unattributed", "not_incurred"):
        harness, row_id = _harness(1, cost_reconciliation_status=status)
        assert harness.deliver(row_id, "dispatch") is None
        assert harness.queries == 0


def test_permanent_rejection_ends_the_schedule() -> None:
    harness, row_id = _harness(AzureMLRequestError("query", 401, "RBACAccessDenied"))
    outcome = harness.deliver(row_id, "dispatch")
    row = harness.rows[row_id]
    assert outcome.status == "error"
    assert row.cost_reconciliation_status == "error"
    assert row.cost_next_attempt_at is None
