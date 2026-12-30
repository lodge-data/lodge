"""The kinds of work a durable goal can park on, and how each is probed.

Split out of :mod:`backend.core.agent.goal_wait` so that module keeps the
park/sweep mechanics and this one keeps the catalog. A new kind declares the
verbs and ``domain_events.asset_kind`` its publisher stamps (the subject id
in ``asset_id``) plus a probe for its current state; it needs no schema
change.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Callable

from sqlmodel import Session

from backend.models.events.domain_events import DomainEvent

# The verbs a terminal entity-resolution run publishes. Declared here, not
# imported from the publisher, so this module states exactly what it matches
# on; a test in backend/tests/core/agent/test_goal_background_wait.py asserts
# these are identical to the publisher's constants, so drift fails loudly
# instead of silently parking goals on a verb nothing emits.
ENTITY_RESOLUTION_RUN_COMPLETED_VERB = "entity.resolution.run.completed"
ENTITY_RESOLUTION_RUN_FAILED_VERB = "entity.resolution.run.failed"
ENTITY_RESOLUTION_RUN_CANCELLED_VERB = "entity.resolution.run.cancelled"
ENTITY_RESOLUTION_RUN_TERMINAL_VERBS: tuple[str, ...] = (
    ENTITY_RESOLUTION_RUN_COMPLETED_VERB,
    ENTITY_RESOLUTION_RUN_FAILED_VERB,
    ENTITY_RESOLUTION_RUN_CANCELLED_VERB,
)

# The asset kind those events carry, with the run id in ``asset_id``. Declared
# here for the same reason as the verbs, and covered by the same drift test.
ENTITY_RESOLUTION_RUN_EVENT_ASSET_KIND = "entity_resolution_run"

WAIT_KIND_ENTITY_RESOLUTION_RUN = "entity_resolution_run"

# A decision card closes once: answered or dismissed. Same drift rule: the
# input-request tests assert these match the service's constants.
INPUT_REQUEST_ANSWERED_VERB = "agent.input_answered"
INPUT_REQUEST_DISMISSED_VERB = "agent.input_dismissed"
INPUT_REQUEST_EVENT_ASSET_KIND = "agent_input_request"
WAIT_KIND_INPUT_REQUEST = "input_request"
WAIT_KIND_CONNECTOR_IMPORT = "connector_import"
WAIT_KIND_MANAGED_PIPELINE_RUN = "managed_pipeline_run"
WAIT_KIND_TABULAR_MATERIALIZATION = "tabular_materialization"
WAIT_KIND_OPERATION_RUN = "operation_run"
WAIT_KIND_BRANCH_RUN = "branch_run"
WAIT_KIND_EMBEDDING_REFRESH = "embedding_refresh"
WAIT_KIND_MAPPING_PURGE = "mapping_purge"


@dataclass(frozen=True)
class SubjectState:
    """Current state of the job a goal wants to wait for."""

    exists: bool
    status: str
    terminal: bool
    description: str
    # What a resumed agent should do about it. Only a state with something to
    # read may say so: an approved action has not run, so it has no result.
    next_step: str = "read its result and continue the objective"
    # Whether the state is a person's to change, so a timeout means nobody has
    # answered yet and not that a job may have died.
    awaits_person: bool = False


@dataclass(frozen=True)
class WaitScope:
    """The project a wait belongs to, and that project's owning tenant.

    A probe reads a row by primary key, so without this the agent could park
    on -- and be told the status and entity type of -- another tenant's job.
    The tenant is read from the PROJECT rather than from the conversation or
    the goal: those rows are stamped from the ambient tenant at insert and are
    legitimately NULL on a NULL-tenant deployment, while the project is the
    row that actually owns the tenancy.
    """

    project_id: uuid.UUID
    tenant_id: uuid.UUID | None


@dataclass(frozen=True)
class WaitKind:
    """One kind of background job a goal can park on."""

    kind: str
    label: str
    verbs: tuple[str, ...]
    # The ``domain_events.asset_kind`` this job's publisher stamps, with the
    # subject id in ``asset_id``. Both columns are indexed.
    asset_kind: str
    probe: Callable[[Session, uuid.UUID, WaitScope], SubjectState]
    # How the resumed agent is told what happened. ``None`` uses the generic
    # notice, which keeps only scalar payload values; a kind whose result is
    # structured (a person's answer) renders it whole instead.
    describe_event: Callable[[DomainEvent], str] | None = None


# One message for "no such run" and for "a run with that id exists in someone
# else's project". Distinguishing them would turn the refusal into an
# existence-and-status oracle for ids the caller is guessing.
_UNKNOWN_RUN_DESCRIPTION = "no entity resolution run with that id is visible here"
_UNKNOWN_REQUEST_DESCRIPTION = "no decision card with that id is visible here"


def _probe_entity_resolution_run(
    session: Session,
    subject_id: uuid.UUID,
    scope: WaitScope,
) -> SubjectState:
    from backend.models.knowledge.identity_resolution import (
        RESOLUTION_RUN_CANCELLED,
        RESOLUTION_RUN_COMPLETED,
        RESOLUTION_RUN_FAILED,
        EntityResolutionRun,
    )

    run = session.get(EntityResolutionRun, subject_id)
    if run is None or run.project_id != scope.project_id or run.tenant_id != scope.tenant_id:
        return SubjectState(
            exists=False,
            status="unknown",
            terminal=False,
            description=_UNKNOWN_RUN_DESCRIPTION,
        )
    terminal_statuses = {
        RESOLUTION_RUN_COMPLETED,
        RESOLUTION_RUN_FAILED,
        RESOLUTION_RUN_CANCELLED,
    }
    return SubjectState(
        exists=True,
        status=run.status,
        terminal=run.status in terminal_statuses,
        description=f"entity resolution run for {run.entity_type_name} is {run.status}",
    )


def _probe_input_request(
    session: Session,
    subject_id: uuid.UUID,
    scope: WaitScope,
) -> SubjectState:
    from backend.models.agent_input_requests import AgentInputRequest

    row = session.get(AgentInputRequest, subject_id)
    if row is None or row.project_id != scope.project_id or row.tenant_id != scope.tenant_id:
        return SubjectState(
            exists=False,
            status="unknown",
            terminal=False,
            description=_UNKNOWN_REQUEST_DESCRIPTION,
        )
    return SubjectState(
        exists=True,
        status=row.status,
        terminal=row.status != "pending",
        description=f"decision card {row.title!r} is {row.status}",
    )


def _describe_input_request_event(event: DomainEvent) -> str:
    payload = event.payload if isinstance(event.payload, dict) else {}
    title = str(payload.get("title") or "your decision card")
    if event.verb == INPUT_REQUEST_DISMISSED_VERB:
        return (
            f"The person dismissed the decision card {title!r} without answering it. "
            "You were resumed automatically. Do not ask the same question again; "
            "continue with what you can do without it, or record why you cannot."
        )
    answer = json.dumps(payload.get("answer"), ensure_ascii=False)
    return (
        f"The person answered the decision card {title!r} "
        f"(request {payload.get('request_id')}). Answer: {answer}. "
        "You were resumed automatically; continue the objective using this answer."
    )


def _probe_work(
    session: Session, subject_id: uuid.UUID, scope: WaitScope, kind: str
) -> SubjectState:
    from backend.core.agent.goal_wait_subjects import probe_subject

    return probe_subject(session, kind, subject_id, scope)


WAIT_KINDS: dict[str, WaitKind] = {
    WAIT_KIND_ENTITY_RESOLUTION_RUN: WaitKind(
        kind=WAIT_KIND_ENTITY_RESOLUTION_RUN,
        label="entity resolution run",
        verbs=ENTITY_RESOLUTION_RUN_TERMINAL_VERBS,
        asset_kind=ENTITY_RESOLUTION_RUN_EVENT_ASSET_KIND,
        probe=_probe_entity_resolution_run,
    ),
    WAIT_KIND_INPUT_REQUEST: WaitKind(
        kind=WAIT_KIND_INPUT_REQUEST,
        label="decision card",
        verbs=(INPUT_REQUEST_ANSWERED_VERB, INPUT_REQUEST_DISMISSED_VERB),
        asset_kind=INPUT_REQUEST_EVENT_ASSET_KIND,
        probe=_probe_input_request,
        describe_event=_describe_input_request_event,
    ),
    WAIT_KIND_CONNECTOR_IMPORT: WaitKind(
        kind=WAIT_KIND_CONNECTOR_IMPORT,
        label="connector import",
        verbs=(),
        asset_kind="ingestion_job",
        probe=lambda session, subject_id, scope: _probe_work(
            session, subject_id, scope, WAIT_KIND_CONNECTOR_IMPORT
        ),
    ),
    WAIT_KIND_MANAGED_PIPELINE_RUN: WaitKind(
        kind=WAIT_KIND_MANAGED_PIPELINE_RUN,
        label="pipeline run",
        verbs=(),
        asset_kind="managed_pipeline_run",
        probe=lambda session, subject_id, scope: _probe_work(
            session, subject_id, scope, WAIT_KIND_MANAGED_PIPELINE_RUN
        ),
    ),
    WAIT_KIND_TABULAR_MATERIALIZATION: WaitKind(
        kind=WAIT_KIND_TABULAR_MATERIALIZATION,
        label="mapping run",
        verbs=(),
        asset_kind="tabular_materialization_run",
        probe=lambda session, subject_id, scope: _probe_work(
            session, subject_id, scope, WAIT_KIND_TABULAR_MATERIALIZATION
        ),
    ),
    WAIT_KIND_OPERATION_RUN: WaitKind(
        kind=WAIT_KIND_OPERATION_RUN,
        label="governed action",
        verbs=(),
        asset_kind="ontology_operation",
        probe=lambda session, subject_id, scope: _probe_work(
            session, subject_id, scope, WAIT_KIND_OPERATION_RUN
        ),
    ),
    WAIT_KIND_BRANCH_RUN: WaitKind(
        kind=WAIT_KIND_BRANCH_RUN,
        label="branch run",
        verbs=(),
        asset_kind="project_branch_run",
        probe=lambda session, subject_id, scope: _probe_work(
            session, subject_id, scope, WAIT_KIND_BRANCH_RUN
        ),
    ),
    WAIT_KIND_EMBEDDING_REFRESH: WaitKind(
        kind=WAIT_KIND_EMBEDDING_REFRESH,
        label="search index refresh",
        verbs=(),
        asset_kind="entity_embedding_reconcile_run",
        probe=lambda session, subject_id, scope: _probe_work(
            session, subject_id, scope, WAIT_KIND_EMBEDDING_REFRESH
        ),
    ),
    WAIT_KIND_MAPPING_PURGE: WaitKind(
        kind=WAIT_KIND_MAPPING_PURGE,
        label="mapping cleanup",
        verbs=(),
        asset_kind="tabular_mapping_purge_run",
        probe=lambda session, subject_id, scope: _probe_work(
            session, subject_id, scope, WAIT_KIND_MAPPING_PURGE
        ),
    ),
}


__all__ = [
    "ENTITY_RESOLUTION_RUN_CANCELLED_VERB",
    "ENTITY_RESOLUTION_RUN_COMPLETED_VERB",
    "ENTITY_RESOLUTION_RUN_EVENT_ASSET_KIND",
    "ENTITY_RESOLUTION_RUN_FAILED_VERB",
    "ENTITY_RESOLUTION_RUN_TERMINAL_VERBS",
    "INPUT_REQUEST_ANSWERED_VERB",
    "INPUT_REQUEST_DISMISSED_VERB",
    "INPUT_REQUEST_EVENT_ASSET_KIND",
    "SubjectState",
    "WAIT_KINDS",
    "WAIT_KIND_ENTITY_RESOLUTION_RUN",
    "WAIT_KIND_INPUT_REQUEST",
    "WAIT_KIND_OPERATION_RUN",
    "WaitKind",
    "WaitScope",
]
