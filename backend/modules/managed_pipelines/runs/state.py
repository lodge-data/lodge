"""Managed-pipeline run-node state transition contract."""

from __future__ import annotations

import traceback as _traceback
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from backend.core.connectors.sources.errors import redact_secrets
from backend.core.jobs.failure_codes import ERROR_CODE_KEY, failure_code
from backend.core.public_errors import INTERNAL, advice_for_kind, looks_raw, public_error_text
from backend.models.pipelines import (
    ManagedPipelineRunEventKind,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
)

TERMINAL_RUN_STATUSES = frozenset(
    {
        ManagedPipelineRunStatus.SUCCEEDED.value,
        ManagedPipelineRunStatus.FAILED.value,
        ManagedPipelineRunStatus.BLOCKED.value,
        ManagedPipelineRunStatus.CANCELLED.value,
        ManagedPipelineRunStatus.SKIPPED.value,
    }
)
#: Why a step was not run when only part of the pipeline was asked for.
OUTSIDE_PARTIAL_SCOPE = "outside partial run scope"

OPEN_RUN_NODE_STATUSES = frozenset(
    {
        ManagedPipelineRunStatus.PENDING.value,
        ManagedPipelineRunStatus.RUNNING.value,
        # A gate node parked on a mid-chain approval is not terminal: downstream
        # dependents must WAIT for it (never be marked blocked/skipped), and a
        # run teardown that cancels open nodes must include it. Treating it as
        # open keeps the graph readiness + teardown logic correct.
        ManagedPipelineRunStatus.AWAITING_APPROVAL.value,
    }
)

# Maps a node's current status to the event kind emitted when it just
# transitioned into that status. PENDING is intentionally absent: retry resets
# should be quiet, while the subsequent RUNNING transition is still audited.
NODE_STATUS_EVENT_KIND: dict[str, str] = {
    ManagedPipelineRunStatus.RUNNING.value: ManagedPipelineRunEventKind.NODE_STARTED.value,
    ManagedPipelineRunStatus.SUCCEEDED.value: ManagedPipelineRunEventKind.NODE_SUCCEEDED.value,
    ManagedPipelineRunStatus.FAILED.value: ManagedPipelineRunEventKind.NODE_FAILED.value,
    ManagedPipelineRunStatus.BLOCKED.value: ManagedPipelineRunEventKind.NODE_BLOCKED.value,
    ManagedPipelineRunStatus.CANCELLED.value: ManagedPipelineRunEventKind.NODE_CANCELLED.value,
    ManagedPipelineRunStatus.SKIPPED.value: ManagedPipelineRunEventKind.NODE_SKIPPED.value,
}

NODE_EVENT_MESSAGE_CAP = 512


@dataclass(frozen=True)
class NodeTransitionEvent:
    node_key: str
    kind: str
    payload: dict[str, Any]


def status_snapshot(run_nodes: dict[str, ManagedPipelineRunNode]) -> dict[str, str]:
    """Snapshot ``{node_key: status}`` for a later transition diff."""
    return {key: node.status for key, node in run_nodes.items()}


def node_event_payload(node: ManagedPipelineRunNode) -> dict[str, Any]:
    """Compose the small audit payload for a per-node status transition."""
    payload: dict[str, Any] = {
        "node_type": node.node_type,
        "attempt": node.attempt_count,
    }
    if node.status == ManagedPipelineRunStatus.SUCCEEDED.value:
        payload["counts"] = dict(node.counts or {})
        payload["output_assets"] = len(node.output_assets or [])
    elif node.status in {
        ManagedPipelineRunStatus.FAILED.value,
        ManagedPipelineRunStatus.BLOCKED.value,
    }:
        samples = node.error_samples or []
        if samples:
            first = samples[0] or {}
            if isinstance(first, dict):
                payload["message"] = redacted_message(
                    first.get("message", ""), cap=NODE_EVENT_MESSAGE_CAP
                )
                if first.get("kind"):
                    payload["kind"] = str(first["kind"])[:64]
    elif node.status in {
        ManagedPipelineRunStatus.SKIPPED.value,
        ManagedPipelineRunStatus.CANCELLED.value,
    }:
        if node.skipped_reason:
            payload["reason"] = redacted_message(node.skipped_reason)
    return payload


# Their text names code (a dict key, an attribute), never something a person did.
_PROGRAMMING_ERRORS = (AssertionError, AttributeError, IndexError, KeyError, NameError, TypeError)


def unexpected_failure_message(exc: BaseException) -> str:
    """A step's unhandled error in plain words; the class and traceback stay in its sample."""
    advice = advice_for_kind(type(exc).__name__)
    if advice:
        return advice
    detail = str(exc).strip()
    if not detail or isinstance(exc, _PROGRAMMING_ERRORS):
        return INTERNAL
    # A library's message often carries no marker of its own; its module does.
    qualified = f"{type(exc).__module__}.{type(exc).__qualname__}: {detail}"
    return public_error_text(qualified) if looks_raw(qualified) else detail


def redacted_message(value: Any, *, cap: int | None = None) -> str:
    message = redact_secrets(str(value))
    if cap is None:
        return message
    return message[:cap]


def node_transition_events(
    before: dict[str, str],
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[NodeTransitionEvent]:
    """Return transition events for nodes whose status changed since ``before``."""
    events: list[NodeTransitionEvent] = []
    for node_key, node in run_nodes.items():
        prev = before.get(node_key)
        if prev == node.status:
            continue
        kind = NODE_STATUS_EVENT_KIND.get(node.status)
        if kind is None:
            continue
        events.append(
            NodeTransitionEvent(
                node_key=node_key,
                kind=kind,
                payload=node_event_payload(node),
            )
        )
    return events


def mark_node_running(node: ManagedPipelineRunNode, now: datetime) -> None:
    if node.started_at is None:
        node.started_at = now
    node.status = ManagedPipelineRunStatus.RUNNING.value


def mark_node_succeeded(
    node: ManagedPipelineRunNode,
    *,
    now: datetime,
    counts: Optional[dict[str, Any]] = None,
    output_assets: Optional[list[dict[str, Any]]] = None,
) -> None:
    node.status = ManagedPipelineRunStatus.SUCCEEDED.value
    node.completed_at = now
    node.counts = counts or {}
    node.output_assets = output_assets or []
    node.skipped_reason = None


def build_error_sample(
    *,
    message: str,
    traceback: Optional[str] = None,
    kind: Optional[str] = None,
    where: Optional[str] = None,
    row_index: Optional[int] = None,
    cause: Optional[BaseException] = None,
) -> dict[str, Any]:
    """Construct one backwards-compatible ``error_samples[]`` entry.

    ``cause`` adds ``error_code`` when the failure is one the user fixes in
    settings (see ``backend.core.jobs.failure_codes``).
    """
    sample: dict[str, Any] = {"message": redacted_message(message)}
    code = failure_code(cause)
    if code is not None:
        sample[ERROR_CODE_KEY] = code
    if traceback:
        sample["traceback"] = redact_secrets(traceback)
    if kind:
        sample["kind"] = str(kind)[:64]
    if where:
        sample["where"] = str(where)[:256]
    if row_index is not None:
        sample["row_index"] = row_index
    return sample


def capture_traceback(exc: Optional[BaseException]) -> Optional[str]:
    if exc is None:
        return None
    return "".join(_traceback.format_exception(type(exc), exc, exc.__traceback__))


def mark_node_failed(
    node: ManagedPipelineRunNode,
    *,
    now: datetime,
    message: str,
    status: str = ManagedPipelineRunStatus.FAILED.value,
    exc: Optional[BaseException] = None,
    kind: Optional[str] = None,
    where: Optional[str] = None,
    include_traceback: bool = True,
) -> None:
    """Record a terminal step failure.

    ``exc`` supplies the failure code and, unless ``include_traceback`` is
    false (an expected error whose message says everything), the traceback.
    """
    node.status = status
    if node.started_at is None:
        node.started_at = now
    node.completed_at = now
    node.error_samples = [
        build_error_sample(
            message=message,
            traceback=capture_traceback(exc) if include_traceback else None,
            kind=kind,
            where=where,
            cause=exc,
        )
    ]


def mark_node_skipped(
    node: ManagedPipelineRunNode,
    *,
    now: datetime,
    reason: str,
) -> None:
    node.status = ManagedPipelineRunStatus.SKIPPED.value
    node.completed_at = now
    node.skipped_reason = redacted_message(reason)


def refund_attempt(node: ManagedPipelineRunNode) -> None:
    """Return the attempt a node was dispatched with when it never really ran."""
    node.attempt_count = max(0, node.attempt_count - 1)


def defer_node(node: ManagedPipelineRunNode, counts: dict[str, Any]) -> None:
    """Put a step that never really ran back to pending, saying what it waits on."""
    node.status = ManagedPipelineRunStatus.PENDING.value
    node.started_at = None
    node.completed_at = None
    node.counts = counts
    refund_attempt(node)


def reset_node_for_retry(
    node: ManagedPipelineRunNode,
    *,
    message: str,
    exc: Optional[BaseException] = None,
) -> None:
    node.status = ManagedPipelineRunStatus.PENDING.value
    node.started_at = None
    node.completed_at = None
    node.output_assets = []
    node.counts = {}
    node.skipped_reason = None
    samples = list(node.error_samples or [])
    samples.append(build_error_sample(message=message, traceback=capture_traceback(exc), cause=exc))
    # Retry policy is capped separately, so this list is bounded by the actual
    # attempts. Keep every attempt: dropping older failures destroys the only
    # evidence that a supposedly repeated error changed between retries.
    node.error_samples = samples
