"""Withhold pipeline run details whose input evidence cannot be verified."""

from __future__ import annotations

from typing import Any

from backend.core.public_errors import advice_for_kind
from backend.models.pipelines import (
    ManagedPipelineRunEvent,
    ManagedPipelineRunEventRead,
    ManagedPipelineRunNodeRead,
    ManagedPipelineRunRead,
)

INPUTS_NOT_VERIFIED = "inputs_not_verified"
# Reasons a whole run is withheld from its reader.
ACCESS_REFRESHING = "access_refreshing"
INPUTS_NOT_READABLE = "inputs_not_readable"
_WITHHELD_BECAUSE = {
    INPUTS_NOT_VERIFIED: "the step's inputs were not verified",
    ACCESS_REFRESHING: "access to the pipeline's tables is being recalculated",
    INPUTS_NOT_READABLE: "the run saved content you cannot read",
}
_WITHHELD_NODE_STATE: dict[str, Any] = {
    "input_fingerprints": {},
    "counts": {},
    "error_samples": [],
    "skipped_reason": None,
}
# These values can quote data from any step, including unverified inputs.
_WITHHELD_AGGREGATE_KEYS = (
    "row_count",
    "processed_files",
    "test_report",
    "ontology_failure",
    "stream_terminal_reason",
)


def _without_unverified_counts(counts: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in counts.items() if key not in _WITHHELD_AGGREGATE_KEYS}


def _withheld_nodes(nodes, reason: str, withheld_ids=None):
    """Node reads with withheld state removed, and the run's safe error line.

    Only nodes in ``withheld_ids`` are withheld (every node when it is None).
    The error line names the first withheld failed step, its status and the
    advice its error kind maps to, none of which quote input data.
    """
    node_reads = []
    explanation = None
    for node in nodes:
        read = ManagedPipelineRunNodeRead.model_validate(node)
        if withheld_ids is None or node.id in withheld_ids:
            first = (node.error_samples or [{}])[0]
            if explanation is None and isinstance(first, dict) and first.get("message"):
                explanation = _withheld_error_summary(
                    node, first.get("kind"), reason, str(first["message"])
                )
            read = read.model_copy(
                update={
                    **_WITHHELD_NODE_STATE,
                    "output_assets": [],
                    "content_withheld_reason": reason,
                }
            )
        node_reads.append(read)
    return node_reads, explanation


def _withheld_summary(run, explanation: str | None, reason: str) -> str | None:
    if run.terminal_error_summary is None:
        return None
    return explanation or f"Run error details are withheld because {_WITHHELD_BECAUSE[reason]}."


def _run_read_with_unverified_steps(run, nodes, unverified_ids) -> ManagedPipelineRunRead:
    """Keep status visible while withholding state quoted from unverified inputs."""
    node_reads, explanation = _withheld_nodes(nodes, INPUTS_NOT_VERIFIED, unverified_ids)
    return ManagedPipelineRunRead.model_validate(run).model_copy(
        update={
            "nodes": node_reads,
            "terminal_error_summary": _withheld_summary(run, explanation, INPUTS_NOT_VERIFIED),
            "aggregate_counts": _without_unverified_counts(run.aggregate_counts or {}),
            "input_fingerprints": {},
            "output_assets": [],
            "content_withheld": bool(run.input_fingerprints or run.output_assets),
        }
    )


def _run_read_refused(run, nodes, reason: str) -> ManagedPipelineRunRead:
    """Withhold every saved detail of a run its reader may not verify.

    Status, the failed step and the advice its error kind maps to quote no
    input data, so a failed run still says where and how it failed.
    """
    node_reads, explanation = _withheld_nodes(nodes, reason)
    return ManagedPipelineRunRead.model_validate(run).model_copy(
        update={
            "content_withheld": True,
            "content_withheld_reason": reason,
            "service_identity": None,
            "input_fingerprints": {},
            "output_assets": [],
            "aggregate_counts": {},
            "terminal_error_summary": _withheld_summary(run, explanation, reason),
            "nodes": node_reads,
        }
    )


# What a withheld step's events keep: enough to show that it ran and how.
_WITHHELD_EVENT_KEYS = ("node_type", "attempt")
# Run-level event fields that quote step state the run read may withhold.
_RUN_EVENT_COUNT_KEYS = ("aggregate_counts", "counts")


def _run_events_read(
    read: ManagedPipelineRunRead, events: list[ManagedPipelineRunEvent]
) -> list[ManagedPipelineRunEventRead]:
    """Apply the run read's withholding to the run's persisted events.

    Events copy step errors, counts, and progress messages as they happen,
    so a step whose inputs were not verified would otherwise show here what
    the run read withholds.
    """
    withheld = {
        node.node_key: node.content_withheld_reason
        for node in read.nodes
        if node.content_withheld_reason
    }
    rows = [ManagedPipelineRunEventRead.model_validate(event) for event in events]
    if not withheld:
        return rows
    redacted = []
    for row in rows:
        if row.node_key is not None:
            if row.node_key in withheld:
                payload = {k: row.payload[k] for k in _WITHHELD_EVENT_KEYS if k in row.payload}
                payload["content_withheld_reason"] = withheld[row.node_key]
                row = row.model_copy(update={"payload": payload})
        else:
            row = row.model_copy(update={"payload": _withheld_run_event_payload(row.payload, read)})
        redacted.append(row)
    return redacted


def _withheld_run_event_payload(
    payload: dict[str, Any], read: ManagedPipelineRunRead
) -> dict[str, Any]:
    payload = dict(payload)
    if "terminal_error_summary" in payload:
        # The read already replaced a summary quoting a withheld step.
        payload["terminal_error_summary"] = read.terminal_error_summary
    for key in _RUN_EVENT_COUNT_KEYS:
        if isinstance(payload.get(key), dict):
            payload[key] = _without_unverified_counts(payload[key])
    return payload


#: Kinds whose stored message Lodge wrote before the step read any input: it
#: names the connection and who can restart it, never row data. A blocked
#: step's fix is in it, so withholding it leaves the reader nothing to act on.
_INPUT_FREE_KINDS = frozenset({"connection_required"})


def _withheld_error_summary(node, kind: object, reason: str, message: str) -> str:
    if kind in _INPUT_FREE_KINDS:
        return f"Step {node.node_key} {node.status}. {message}"
    # The error class name is internal; only the advice it maps to is shown.
    advice = advice_for_kind(str(kind)) if kind else None
    return (
        f"Step {node.node_key} {node.status}. {advice + ' ' if advice else ''}"
        f"Its error details are withheld because {_WITHHELD_BECAUSE[reason]}."
    )
