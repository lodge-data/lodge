"""The lifecycle contract a background run declares: columns, phases, timings.

Five subsystems each grew their own lease, their own status vocabulary and
their own recovery sweep, so the same class of failure had to be fixed five
times. This module is the shared half: it knows when a run is owned, alive,
moving, late and dead. It knows nothing about how to resume a merge.

The design turns on separating two clocks that every one of those subsystems
had collapsed into one:

- the *liveness* clock (``heartbeat_at`` / ``lease_expires_at``) says a process
  is alive,
- the *progress* clock (``progress_at``) says work is moving.

Fresh liveness with a stale progress clock is a stall: a worker alive inside a
lock wait, a hung socket, or an unbatched DELETE. Stale liveness is death.
Only the liveness clock may authorize a second dispatch (invariant R1); a
stalled run is made visible and is never re-dispatched, because every
double-dispatch this module exists to prevent came from reading silence as
death.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Callable, Optional, Protocol

from sqlalchemy import BigInteger, DateTime, Index, Integer, text
from sqlmodel import Field, SQLModel, col


class RunPhase(str, Enum):
    """Phases the shared lifecycle understands, mapped from local statuses.

    Deliberately not a status vocabulary. Renaming ``completed`` to
    ``succeeded`` would touch CHECK constraints, API contracts, the UI and
    stored agent transcripts and buy nothing, so each subsystem keeps its own
    literals and declares how they map here.
    """

    QUEUED = "queued"
    RUNNING = "running"
    STALLED = "stalled"
    TERMINAL = "terminal"
    #: A declared status the shared lifecycle does not manage (``cancelling``
    #: is the live example). The sweep skips it; the subsystem owns it.
    OTHER = "other"


#: Machine-readable reasons a run ended badly. Closed set on purpose: an
#: operator filtering for "why did this die" must not have to read prose.
FAILURE_ERROR = "error"
FAILURE_DEADLINE_EXCEEDED = "deadline_exceeded"
FAILURE_ATTEMPT_CAP_EXCEEDED = "attempt_cap_exceeded"
FAILURE_INTERRUPTED = "interrupted"
FAILURE_ABANDONED = "abandoned"

FAILURE_KINDS: frozenset[str] = frozenset(
    {
        FAILURE_ERROR,
        FAILURE_DEADLINE_EXCEEDED,
        FAILURE_ATTEMPT_CAP_EXCEEDED,
        FAILURE_INTERRUPTED,
        FAILURE_ABANDONED,
    }
)

#: Status literals are interpolated into partial-index predicates, so they are
#: restricted to a shape that cannot carry SQL.
_STATUS_LITERAL = re.compile(r"^[a-z][a-z0-9_]*$")

#: ``blocked_reason`` and ``failure_kind`` column widths, applied when the
#: shared writers truncate rather than raise. Losing the tail of an
#: explanation is better than losing the row that carries it.
BLOCKED_REASON_MAX_LENGTH = 200
FAILURE_KIND_MAX_LENGTH = 32


@dataclass(frozen=True)
class RunStatusVocabulary:
    """One subsystem's status literals, mapped onto shared phases.

    Exactly one literal is new for every adopter: ``stalled``. It is not
    terminal and entering it does not stop the worker -- it is an
    observability state, and a run that resumes progress returns to
    ``running`` on its next progress write. Killing slow work is the
    deadline's job, and the deadline is a declared bound rather than a guess.
    """

    queued: tuple[str, ...]
    running: str
    stalled: str
    failed: str
    terminal: tuple[str, ...]
    claimed_aliases: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        literals = (
            *self.queued,
            self.running,
            self.stalled,
            self.failed,
            *self.terminal,
            *self.claimed_aliases,
        )
        for literal in literals:
            if not _STATUS_LITERAL.match(literal):
                raise ValueError(
                    f"status literal {literal!r} must match {_STATUS_LITERAL.pattern} "
                    "so it can be embedded in a partial index predicate"
                )
        if not self.queued:
            raise ValueError("a run kind needs at least one queued status")
        if self.failed not in self.terminal:
            raise ValueError(f"failed status {self.failed!r} must be in the terminal set")
        overlap = set(self.terminal) & {
            *self.queued,
            self.running,
            self.stalled,
            *self.claimed_aliases,
        }
        if overlap:
            raise ValueError(f"statuses cannot be both active and terminal: {sorted(overlap)}")
        if self.running == self.stalled:
            raise ValueError("stalled must be a distinct literal from running")

    @property
    def active(self) -> tuple[str, ...]:
        """Statuses the sweep and the fenced writers treat as in flight.

        Every partial index and every active-set query an adopter owns must be
        rebuilt from this tuple. A ``stalled`` literal missing from a partial
        unique index stops blocking enqueue, and two concurrent runs against
        one mapping is the failure that produces.
        """

        return (*self.queued, self.running, self.stalled, *self.claimed_aliases)

    @property
    def claimed(self) -> tuple[str, ...]:
        """Statuses that imply a lease token: everything a worker owns."""

        return (self.running, self.stalled, *self.claimed_aliases)

    def phase(self, status: str | None) -> RunPhase:
        if status is None:
            return RunPhase.OTHER
        if status in self.terminal:
            return RunPhase.TERMINAL
        if status == self.running or status in self.claimed_aliases:
            return RunPhase.RUNNING
        if status == self.stalled:
            return RunPhase.STALLED
        if status in self.queued:
            return RunPhase.QUEUED
        return RunPhase.OTHER


def active_status_predicate(status_field: str, vocabulary: RunStatusVocabulary) -> str:
    """SQL predicate selecting a kind's active statuses, ``stalled`` included.

    Adopters build every partial index from this rather than hand-writing the
    literal list, because the list is exactly what gets forgotten: the
    materialization single-flight index is a partial unique index over
    ``('queued','running')``, and adding ``stalled`` without extending it lets
    two materializations of one mapping run at the same time.
    """

    literals = ", ".join(f"'{status}'" for status in vocabulary.active)
    return f"{status_field} IN ({literals})"


def run_lease_activity_index(
    table_name: str,
    vocabulary: RunStatusVocabulary,
    *,
    status_field: str = "status",
    name: str | None = None,
) -> Index:
    """The one index the sweep needs on an adopting table.

    Partial on the active statuses, keyed on the liveness clock. The active
    set stays small, so the sweep filters its remaining predicates over this.
    """

    return Index(
        name or f"ix_{table_name}_run_lease_active",
        "lease_expires_at",
        postgresql_where=text(active_status_predicate(status_field, vocabulary)),
    )


def run_dispatch_activity_index(
    table_name: str,
    vocabulary: RunStatusVocabulary,
    *,
    status_field: str = "status",
    name: str | None = None,
) -> Index:
    """Partial index used to find queued rows whose broker offer expired."""

    queued = ", ".join(f"'{status}'" for status in vocabulary.queued)
    return Index(
        name or f"ix_{table_name}_run_dispatch_active",
        "dispatch_expires_at",
        postgresql_where=text(f"{status_field} IN ({queued})"),
    )


#: ``DateTime(timezone=True)`` as an instance, kept behind ``Any`` because
#: SQLModel types ``sa_type`` as a class. Sharing one type instance across the
#: mixin's columns is safe -- SQLAlchemy type objects are immutable and are
#: routinely shared -- while sharing a ``Column`` object would not be, which is
#: why this mixin uses ``sa_type`` rather than ``sa_column``.
_UTC_TIMESTAMP: Any = DateTime(timezone=True)


class RunLeaseMixin(SQLModel):
    """Timing columns every adopting run table carries, under one set of names.

    Each column exists separately because the alternatives were already tried
    and each failed:

    - ``updated_at`` cannot mean "a process is alive": ``TimestampMixin``
      bumps it on any write, so it moves when nothing is working.
    - ``heartbeat_at`` cannot mean "work is moving": a worker blocked inside a
      45-minute DELETE beats happily for the whole 45 minutes.
    - ``started_at`` cannot carry run age: two subsystems reset it on every
      reclaim, so a run that has been alive for an hour reads as one minute
      old. ``first_claimed_at`` is added rather than redefining ``started_at``
      so existing rows keep meaning what they meant.

    ``deadline_at IS NULL`` is tolerated while lifecycle migrations roll out;
    the reconciliation migration bounds legacy active rows once every adopter
    has the shared columns. ``progress_at IS NULL`` falls back to
    ``first_claimed_at``, and a row with neither is never declared stalled.
    """

    #: Fencing token. Every write to a claimed row carries
    #: ``WHERE lease_token = :mine`` and checks rowcount (invariant F1);
    #: zero rows means the lease is gone and the worker must abort.
    lease_token: Optional[uuid.UUID] = Field(default=None)
    #: Liveness clock. Advanced by the heartbeat timer, never by progress.
    lease_expires_at: Optional[datetime] = Field(default=None, sa_type=_UTC_TIMESTAMP)
    heartbeat_at: Optional[datetime] = Field(default=None, sa_type=_UTC_TIMESTAMP)
    #: Progress clock. Advanced only when a work counter actually moved, so a
    #: loop republishing the same total does not read as progress.
    progress_at: Optional[datetime] = Field(default=None, sa_type=_UTC_TIMESTAMP)
    #: Absolute ceiling, written at enqueue and never rewritten, so it
    #: survives every reclaim.
    deadline_at: Optional[datetime] = Field(default=None, sa_type=_UTC_TIMESTAMP)
    first_claimed_at: Optional[datetime] = Field(default=None, sa_type=_UTC_TIMESTAMP)
    #: Broker-offer timing, separate from actor-owned execution leases.
    last_dispatched_at: Optional[datetime] = Field(default=None, sa_type=_UTC_TIMESTAMP)
    dispatch_expires_at: Optional[datetime] = Field(default=None, sa_type=_UTC_TIMESTAMP)
    dispatch_count: int = Field(
        default=0,
        sa_type=Integer,
        sa_column_kwargs={"nullable": False, "server_default": text("0")},
    )
    attempt_count: int = Field(
        default=0,
        sa_type=Integer,
        sa_column_kwargs={"nullable": False, "server_default": text("0")},
    )
    work_units_done: int = Field(
        default=0,
        sa_type=BigInteger,
        sa_column_kwargs={"nullable": False, "server_default": text("0")},
    )
    work_units_total: Optional[int] = Field(default=None, sa_type=BigInteger)
    failure_kind: Optional[str] = Field(default=None, max_length=FAILURE_KIND_MAX_LENGTH)
    #: Why a run is not running. An admission-starved run that sits at
    #: ``queued`` with an empty progress blob and no error is indistinguishable
    #: from a lost queue message; this is the difference.
    blocked_reason: Optional[str] = Field(default=None, max_length=BLOCKED_REASON_MAX_LENGTH)


class RunDispatch(Protocol):
    """Offer a queued run to its worker without claiming execution ownership."""

    def __call__(
        self,
        *,
        run_id: uuid.UUID,
        project_branch_id: uuid.UUID | None,
    ) -> None: ...


@dataclass(frozen=True)
class InterruptedRunVerdict:
    """A kind's ruling on an attempt whose worker stopped before finishing.

    With no ``error`` the run replays: the attempt is handed back and the run
    returns to the queue, as for a worker interrupt, because the kind has
    evidence the attempt changed nothing a second attempt could repeat. With
    an ``error`` the run fails with it, and it must tell the operator what
    happened and what to do next.
    """

    error: Optional[str] = None

    @property
    def replay(self) -> bool:
        return self.error is None


#: Reads a run row (a dead one, or one its worker is being interrupted out of)
#: and rules on it. ``None`` means the kind has no opinion about this row.
InterruptedRunJudge = Callable[[Any], Optional[InterruptedRunVerdict]]


#: Slack past a kind's ``max_duration`` before dramatiq's last-resort thread
#: kill fires. Wide enough to cover ``deadline_grace`` plus the cooperative
#: unwind of a run that observed its deadline late, inside one long statement.
ACTOR_TIME_LIMIT_MARGIN = timedelta(hours=1)


@dataclass(frozen=True)
class RunKind:
    """Everything the shared lifecycle needs to know about one run type.

    The timing relations are validated here, at import, because declaring
    them is the real product of this design: it forces each subsystem to know
    how long its quietest code path is. Any path that can stay silent longer
    than ``stall_after / 2`` has to be batched or has to report.
    """

    name: str
    model: type[SQLModel]
    statuses: RunStatusVocabulary
    #: What the run counts, singular: "row", "document", "entity".
    work_unit: str
    lease_ttl: timedelta
    heartbeat_interval: timedelta
    reclaim_grace: timedelta
    stall_after: timedelta
    queued_stall_after: timedelta
    #: Required and non-null. There is no "no deadline" run kind.
    max_duration: timedelta
    max_attempts: int
    statement_timeout: timedelta
    lock_timeout: timedelta
    dispatch: RunDispatch
    dispatch_ttl: timedelta = timedelta(minutes=2)
    #: Loads the dramatiq actor ``dispatch`` sends to (imported on use: actor
    #: modules import back into the run kinds). Recovery reads that actor's
    #: queue and renews an expired reservation without sending while the run's
    #: previous offer is still undelivered (``pending_offers``). ``None`` keeps
    #: the send on every expiry.
    offer_actor: Optional[Callable[[], Any]] = None
    #: Further actors ``dispatch`` may send to, for a kind with more than one
    #: queue. Recovery counts an offer pending on any of them.
    other_offer_actors: tuple[Callable[[], Any], ...] = ()
    #: Widen the server's idle-in-transaction kill (60s on Azure PG) for this
    #: kind's transactions. Kinds whose phases legitimately idle
    #: mid-transaction through long compute (a materialization's spill folds,
    #: an agent generation) declare a bound here; ``None`` keeps the server
    #: default. Applied with SET LOCAL, so it dies with the transaction and
    #: can never ride a pooled connection into unrelated work.
    idle_in_transaction_timeout: Optional[timedelta] = None
    branch_scoped: bool = True
    #: The column carrying the branch a row belongs to. Data-plane tables call
    #: it ``project_branch_id``; the branch *control* tables that drive a
    #: branch's own lifecycle call it ``branch_id``, and the branch DML guard
    #: filters bulk writes on whichever name that table uses. A kind declaring
    #: the wrong one would sweep inside a scope where every UPDATE matches zero
    #: rows, which is indistinguishable from a healthy quiet sweep.
    branch_scope_field: str = "project_branch_id"
    status_field: str = "status"
    stage_field: Optional[str] = "stage"
    error_field: Optional[str] = "error"
    completed_at_field: Optional[str] = "completed_at"
    created_at_field: str = "created_at"
    #: Set when the subsystem records operator cancellation on the run row.
    #: The sweep refuses to re-dispatch a run somebody asked to stop.
    cancel_requested_field: Optional[str] = "cancel_requested_at"
    #: Slack after ``deadline_at`` before the sweep terminalizes, so a worker
    #: that is unwinding cooperatively gets to write its own reason first.
    deadline_grace: timedelta = timedelta(minutes=1)
    #: How long a never-claimed run may sit before the sweep dispatches it.
    #: Covers the normal enqueue race: the row is committed before the queue
    #: message is consumed.
    queued_grace: timedelta = timedelta(minutes=2)
    #: Column holding the earliest moment the sweep may offer a queued run
    #: again: a run backing off from contention it cannot wait out in place.
    #: ``None`` means every expired reservation is offered at once.
    dispatch_not_before_field: Optional[str] = None
    #: Global recovery actions per kind per tick. Capacity is shared fairly
    #: across selected scopes; exhaustion is counted and logged.
    recovery_budget: int = 100
    #: Optional per-row attempt ceiling. This is required when one run kind
    #: contains both replay-safe work and irreversible work. The static
    #: ``max_attempts`` remains the upper bound and the default.
    attempt_limit_field: Optional[str] = None
    #: For a kind with rows that must not be replayed blindly (an attempt
    #: limit of one for irreversible work), rules on a dead row before the
    #: attempt budget does. The generic "abandoned after N of N attempts"
    #: failure is right for a crash loop, and wrong for a deploy that killed
    #: work which provably changed nothing, or which needs a precise reason.
    interrupted_run_verdict: Optional[InterruptedRunJudge] = None
    #: Extra column values the recovery sweep writes when it force-fails a run
    #: of this kind (deadline or attempt cap). Called with the sweep's session
    #: and the run id; the values join the same terminal UPDATE. A kind whose
    #: failed runs must report what they already committed supplies this.
    failure_values: Optional[Callable[[Any, uuid.UUID], dict[str, Any]]] = None
    #: Optional admission check for queued runs before recovery reserves a
    #: broker offer. Returning a non-empty reason defers the reservation with
    #: that ``blocked_reason`` instead of pushing an unclaimable message onto
    #: the queue (which would wake scale-to-zero workers only to be refused).
    queued_dispatch_blocker: Optional[Callable[[Any, Any], Optional[str]]] = None

    #: A kind whose work is safely resumable and whose deadline exists only to
    #: bound one slice -- Main compaction is the only adopter today -- may
    #: declare that a deadline breach made WITH progress is not a failure.
    #: ``None`` (the default) keeps every kind's deadline breach a real
    #: failure (``FAILURE_DEADLINE_EXCEEDED``); a kind that sets this to one
    #: of its own terminal statuses gets that status instead, with no
    #: ``failure_kind``, whenever the run's ``work_units_done`` exceeds
    #: ``deadline_continues_progress_floor``. A run that hit the deadline with
    #: no progress is still genuinely stuck, so it still fails and alerts.
    #: This is deliberately per-kind, not a global behaviour change: every
    #: other kind is unaffected because this stays ``None`` for it.
    deadline_continues_status: Optional[str] = None
    #: Work units strictly above this floor count as progress for
    #: ``deadline_continues_status``. Zero by default: any recorded work at
    #: all is progress. Read only when ``deadline_continues_status`` is set.
    deadline_continues_progress_floor: int = 0
    #: Optional ``stage_field`` value to write alongside
    #: ``deadline_continues_status``, so the row reads the same way a normal
    #: same-shaped incomplete outcome does (Main compaction reuses
    #: ``compaction_member.INCOMPLETE``). Ignored when ``stage_field`` is
    #: ``None``.
    deadline_continues_stage: Optional[str] = None
    #: Column on this kind's model carrying ``work_units_done`` as it stood
    #: when the run started, for a kind whose ``work_units_done`` is
    #: cumulative across runs rather than reset per run (Main compaction's
    #: is seeded from persistent cursors at the start of every slice, so a
    #: large member's later runs all start already carrying millions of
    #: rows). ``None`` (the default) means ``work_units_done`` already reads
    #: as this run's own contribution, which is true for every kind that has
    #: not opted in. Read only by :func:`deadline_breach_outcome`.
    progress_baseline_field: Optional[str] = None

    def __post_init__(self) -> None:
        if not _STATUS_LITERAL.match(self.name):
            raise ValueError(f"run kind name {self.name!r} must match {_STATUS_LITERAL.pattern}")
        if self.heartbeat_interval * 3 > self.lease_ttl:
            raise ValueError(
                f"{self.name}: lease_ttl must cover three missed beats "
                f"({self.heartbeat_interval} * 3 > {self.lease_ttl})"
            )
        if self.reclaim_grace < self.lease_ttl:
            raise ValueError(
                f"{self.name}: reclaim_grace must be at least lease_ttl, so a worker has to "
                "miss its beats and then stay silent for another full TTL before anyone "
                "may take its run"
            )
        if self.max_duration <= timedelta(0):
            raise ValueError(f"{self.name}: max_duration is required and must be positive")
        if self.stall_after <= self.heartbeat_interval:
            raise ValueError(
                f"{self.name}: stall_after must exceed heartbeat_interval, or every run is "
                "stalled between beats"
            )
        if self.stall_after > self.max_duration:
            raise ValueError(
                f"{self.name}: stall_after past max_duration can never fire; the deadline "
                "terminalizes the run first"
            )
        if self.queued_stall_after <= timedelta(0):
            raise ValueError(f"{self.name}: queued_stall_after must be positive")
        if not timedelta(0) < self.dispatch_ttl <= self.queued_stall_after:
            raise ValueError(
                f"{self.name}: dispatch_ttl must be positive and no longer than queued_stall_after"
            )
        if self.queued_grace <= timedelta(0):
            raise ValueError(f"{self.name}: queued_grace must be positive")
        if self.deadline_grace < timedelta(0):
            raise ValueError(f"{self.name}: deadline_grace cannot be negative")
        if self.statement_timeout <= timedelta(0):
            raise ValueError(f"{self.name}: statement_timeout must be positive")
        if self.statement_timeout > self.max_duration:
            raise ValueError(
                f"{self.name}: a run whose single statement can outlive its own deadline "
                "cannot honour that deadline"
            )
        if not timedelta(0) < self.lock_timeout <= timedelta(seconds=15):
            raise ValueError(
                f"{self.name}: lock_timeout must be between 0 and 15 seconds. A writer that "
                "waits forever on a lock while holding every lock it already took is what "
                "freezes every other writer"
            )
        if self.max_attempts < 1:
            raise ValueError(f"{self.name}: max_attempts must be at least 1")
        if self.recovery_budget < 1:
            raise ValueError(f"{self.name}: recovery_budget must be at least 1")
        for attribute in (
            self.status_field,
            self.created_at_field,
            self.stage_field,
            self.error_field,
            self.completed_at_field,
            self.cancel_requested_field,
        ):
            if attribute is not None and not hasattr(self.model, attribute):
                raise ValueError(f"{self.name}: {self.model.__name__} has no column {attribute!r}")
        for required in (
            "lease_token",
            "lease_expires_at",
            "progress_at",
            "deadline_at",
            "dispatch_expires_at",
            "dispatch_count",
        ):
            if not hasattr(self.model, required):
                raise ValueError(
                    f"{self.name}: {self.model.__name__} must mix in RunLeaseMixin "
                    f"(missing {required!r})"
                )
        if self.branch_scoped and not hasattr(self.model, self.branch_scope_field):
            raise ValueError(
                f"{self.name}: branch_scoped kinds need a {self.branch_scope_field} column, "
                "or the sweep would silently visit Main only"
            )
        if self.deadline_continues_status is not None:
            if self.deadline_continues_status not in self.statuses.terminal:
                raise ValueError(
                    f"{self.name}: deadline_continues_status "
                    f"{self.deadline_continues_status!r} must be one of this kind's own "
                    "terminal statuses"
                )
            if self.deadline_continues_progress_floor < 0:
                raise ValueError(
                    f"{self.name}: deadline_continues_progress_floor cannot be negative"
                )
            if self.deadline_continues_stage is not None and self.stage_field is None:
                raise ValueError(
                    f"{self.name}: deadline_continues_stage needs a stage_field to write it to"
                )
        if self.progress_baseline_field is not None and not hasattr(
            self.model, self.progress_baseline_field
        ):
            raise ValueError(
                f"{self.name}: progress_baseline_field "
                f"{self.progress_baseline_field!r} is not a column of {self.model.__name__}"
            )

    def deadline_from(self, started: datetime) -> datetime:
        """The absolute ceiling to stamp at enqueue."""

        return started + self.max_duration

    def actor_time_limit_ms(self) -> int:
        """The dramatiq ``time_limit`` for an actor executing this kind.

        The run's real bound is ``max_duration``: the worker unwinds
        cooperatively at every lease check once ``deadline_at`` passes, and the
        sweep terminalizes the row after ``deadline_grace``. The dramatiq limit
        is the last-resort thread kill behind both, so it must sit past the
        deadline by a margin wide enough that a healthy run finishing its last
        stage is never killed by the broker first. It is per attempt, cannot
        fire inside libpq, and raises a ``BaseException``; a limit shorter than
        the deadline made the broker, not the lifecycle, decide when a run died.
        """

        return int((self.max_duration + ACTOR_TIME_LIMIT_MARGIN).total_seconds() * 1000)

    def heartbeat_seconds(self) -> float:
        return self.heartbeat_interval.total_seconds()


def deadline_breach_outcome(kind: RunKind, run: Any) -> tuple[Optional[str], Optional[str]]:
    """Decide how a run past its deadline terminalizes: ``(status, failure_kind)``.

    Every kind defaults to a real failure: ``(None, FAILURE_DEADLINE_EXCEEDED)``,
    with ``None`` telling the caller to fall back to ``kind.statuses.failed``.
    A kind that declared ``deadline_continues_status`` and whose run made more
    than ``deadline_continues_progress_floor`` work THIS RUN returns that
    status with no failure_kind instead: the budget ran out mid-slice, not
    the work itself.

    ``work_units_done`` is read off ``run`` as this run's own contribution.
    For most kinds that is simply the column; a kind whose
    ``work_units_done`` is cumulative across runs (declared via
    ``progress_baseline_field``) gets it net of the value the column held
    when this run started, so a member whose *earlier* runs made progress
    cannot make a *stuck* later run look alive. A kind that declared the
    baseline field but never recorded one for this run (it died before its
    first progress write) is treated as zero progress, not as "the field is
    absent so count everything" -- the whole point is to never let carried
    history stand in for this run's own work.

    Called from both the recovery sweep (a dead or silent worker) and a
    kind's own cooperative deadline handling (a live worker that observed its
    own deadline), so the two paths cannot disagree about the same run.
    """

    work_units_done = int(getattr(run, "work_units_done", 0) or 0)
    if kind.progress_baseline_field is not None:
        baseline = getattr(run, kind.progress_baseline_field, None)
        work_units_done = max(0, work_units_done - int(baseline)) if baseline is not None else 0
    if (
        kind.deadline_continues_status is not None
        and work_units_done > kind.deadline_continues_progress_floor
    ):
        return kind.deadline_continues_status, None
    return None, FAILURE_DEADLINE_EXCEEDED


def run_column(kind: RunKind, name: str) -> Any:
    """One column of a kind's model, by name.

    Every shared query is built through this because the column names a
    subsystem owns (``status``, ``stage``, ``error``) are declared on the kind
    rather than assumed.
    """

    return col(getattr(kind.model, name))


def run_columns(kind: RunKind, *names: str) -> list[Any]:
    return [run_column(kind, name) for name in names]


__all__ = [
    "BLOCKED_REASON_MAX_LENGTH",
    "FAILURE_ABANDONED",
    "FAILURE_ATTEMPT_CAP_EXCEEDED",
    "FAILURE_DEADLINE_EXCEEDED",
    "FAILURE_ERROR",
    "FAILURE_INTERRUPTED",
    "FAILURE_KINDS",
    "FAILURE_KIND_MAX_LENGTH",
    "InterruptedRunJudge",
    "InterruptedRunVerdict",
    "RunDispatch",
    "RunKind",
    "RunLeaseMixin",
    "RunPhase",
    "RunStatusVocabulary",
    "active_status_predicate",
    "deadline_breach_outcome",
    "run_column",
    "run_columns",
    "run_dispatch_activity_index",
    "run_lease_activity_index",
]
