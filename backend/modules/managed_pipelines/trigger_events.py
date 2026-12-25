"""Start a managed-pipeline run from one webhook-trigger event.

The signed external endpoint and the in-product "Run with inputs" form both
land here, so a run started by a person carries the same delivery record,
idempotency key, and ``input_fingerprints`` shape as one started by a signed
event.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

import jsonschema
from sqlmodel import Session, select

from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineExternalTriggerDelivery,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.external_triggers import (
    DEFAULT_RATE_LIMIT_PER_MINUTE,
    MAX_EXTERNAL_EVENT_BYTES,
    TRIGGER_PAYLOAD_FINGERPRINT_KEY,
    check_external_trigger_rate_limit,
    create_external_delivery,
    external_delivery,
)
from backend.modules.managed_pipelines.runs.execution import start_pipeline_run

TRIGGER_EVENT_ID_FINGERPRINT_KEY = "external_trigger_event_id"
TRIGGER_DELIVERY_ID_FINGERPRINT_KEY = "external_trigger_delivery_id"
TRIGGER_EVENT_FINGERPRINT_KEYS = frozenset(
    {
        TRIGGER_PAYLOAD_FINGERPRINT_KEY,
        TRIGGER_EVENT_ID_FINGERPRINT_KEY,
        TRIGGER_DELIVERY_ID_FINGERPRINT_KEY,
    }
)


@dataclass(frozen=True)
class TriggerEventRun:
    """The event's delivery record, whose ``run_id`` is the run it started."""

    delivery: ManagedPipelineExternalTriggerDelivery
    duplicate: bool

    @property
    def run_id(self) -> uuid.UUID:
        if self.delivery.run_id is None:
            raise ManagedPipelineConflictError("trigger event has no run")
        return self.delivery.run_id


class TriggerRateLimitedError(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("trigger rate limit exceeded")
        self.retry_after = retry_after


def locked_webhook_triggers(
    session: Session,
    definition_id: uuid.UUID,
    trigger_key: str | None = None,
) -> list[ManagedPipelineTrigger]:
    """The definition's enabled webhook triggers, row-locked so two events
    carrying one event id cannot both miss the existing delivery."""
    statement = select(ManagedPipelineTrigger).where(
        ManagedPipelineTrigger.definition_id == definition_id,
        ManagedPipelineTrigger.trigger_type == "webhook",
        ManagedPipelineTrigger.enabled == True,  # noqa: E712 - SQL comparison
    )
    if trigger_key is not None:
        statement = statement.where(ManagedPipelineTrigger.trigger_key == trigger_key)
    return list(session.exec(statement.with_for_update()).all())


def admit_trigger_event(trigger: ManagedPipelineTrigger) -> None:
    """Apply the trigger's per-minute rate limit; raise when it is spent."""
    limit = (trigger.config or {}).get("rate_limit_per_minute", DEFAULT_RATE_LIMIT_PER_MINUTE)
    admitted, retry_after = check_external_trigger_rate_limit(trigger.id, int(limit))
    if not admitted:
        raise TriggerRateLimitedError(retry_after)


def canonical_payload_bytes(payload: dict[str, Any]) -> bytes:
    """The bytes a form-submitted payload is fingerprinted and size-capped by."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def validate_trigger_inputs(trigger: ManagedPipelineTrigger, payload: dict[str, Any]) -> bytes:
    """Validate a person- or agent-supplied payload, naming every bad field.

    Stricter than the signed path in one way: a field the schema does not
    declare is refused unless the schema explicitly allows extra properties,
    because a typed form or tool call has no reason to send one. Returns the
    canonical bytes the event is recorded and fingerprinted by.
    """
    payload_bytes = canonical_payload_bytes(payload)
    if len(payload_bytes) > MAX_EXTERNAL_EVENT_BYTES:
        raise ManagedPipelineValidationError("trigger inputs are too large")
    schema = (trigger.config or {}).get("payload_schema")
    if not isinstance(schema, dict):
        raise ManagedPipelineValidationError("this trigger does not declare its inputs")
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as exc:
        raise ManagedPipelineValidationError(
            f"invalid external trigger schema: {exc.message}"
        ) from exc
    problems: list[str] = []
    properties = schema.get("properties")
    declared = set(properties) if isinstance(properties, dict) else set()
    # patternProperties admits fields by name pattern; leave those to jsonschema.
    closed = schema.get("additionalProperties") in (None, False) and not schema.get(
        "patternProperties"
    )
    if closed:
        problems.extend(f"unknown field {name!r}" for name in sorted(set(payload) - declared))
    # Every problem names the field by key; a titled top-level field is also
    # named by the title the form shows.
    for error in sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(payload),
        key=lambda item: [str(part) for part in item.absolute_path],
    ):
        if closed and error.validator == "additionalProperties" and not error.absolute_path:
            continue  # already named above as unknown fields
        problem = _field_problem(error, properties if isinstance(properties, dict) else {})
        if problem not in problems:
            problems.append(problem)
    if problems:
        raise ManagedPipelineValidationError("invalid trigger inputs: " + "; ".join(problems))
    return payload_bytes


def _field_problem(error: jsonschema.ValidationError, properties: dict[str, Any]) -> str:
    if error.validator == "required":
        missing = [name for name in error.validator_value if name not in (error.instance or {})]
        prefix = ".".join(str(part) for part in error.absolute_path)
        if prefix:
            return "missing required field " + ", ".join(
                repr(f"{prefix}.{name}") for name in missing
            )
        return "missing required field " + ", ".join(
            _field_label(name, properties) for name in missing
        )
    path = [str(part) for part in error.absolute_path]
    if not path:
        return error.message
    name = path[0] if len(path) == 1 else ".".join(path)
    return f"field {_field_label(name, properties)}: {error.message}"


def _field_label(name: str, properties: dict[str, Any]) -> str:
    field = properties.get(name)
    title = field.get("title") if isinstance(field, dict) else None
    return f"{title} ({name!r})" if isinstance(title, str) and title.strip() else repr(name)


def start_trigger_event_run(
    session: Session,
    *,
    project: Project,
    definition: ManagedPipelineDefinition,
    trigger: ManagedPipelineTrigger,
    event_id: str,
    payload: dict[str, Any],
    payload_bytes: bytes,
    actor_id: uuid.UUID | None = None,
    service_identity: str | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> TriggerEventRun:
    """Record the event and start its run, or return the run it already started.

    Re-sending an event id with the same payload returns the original run; a
    different payload under a used event id is a conflict. When the run cannot
    start, the delivery is marked failed (still in the caller's transaction, so
    the caller commits that record) and the error propagates. The caller has
    already validated ``payload`` against the trigger's schema.
    """
    payload_sha256 = hashlib.sha256(payload_bytes).hexdigest()
    existing = external_delivery(session, trigger.id, event_id)
    if existing is not None:
        if existing.payload_sha256 != payload_sha256 or existing.run_id is None:
            raise ManagedPipelineConflictError("event id was already used")
        return TriggerEventRun(delivery=existing, duplicate=True)
    delivery = create_external_delivery(
        session,
        trigger=trigger,
        definition=definition,
        event_id=event_id,
        payload=payload,
        payload_sha256=payload_sha256,
    )
    config = trigger.config or {}
    try:
        run = start_pipeline_run(
            session,
            project=project,
            definition_id=definition.id,
            trigger_reason="webhook",
            actor_id=actor_id,
            service_identity=service_identity,
            trigger_id=trigger.id,
            project_branch_id=project_branch_id,
            run_key=f"external:{trigger.id}:{event_id}",
            input_fingerprints={
                TRIGGER_PAYLOAD_FINGERPRINT_KEY: payload,
                TRIGGER_EVENT_ID_FINGERPRINT_KEY: event_id,
                TRIGGER_DELIVERY_ID_FINGERPRINT_KEY: str(delivery.id),
            },
            target_node_keys=list(config.get("target_node_keys") or []),
            start_node_keys=list(config.get("start_node_keys") or []),
            include_downstream=True,
            advance_immediately=False,
        )
    except (ManagedPipelineConflictError, ManagedPipelineValidationError) as exc:
        delivery.status = "failed"
        delivery.error = str(exc)
        session.add(delivery)
        raise
    delivery.run_id = run.id
    delivery.status = "enqueued"
    trigger.last_fire_at = delivery.created_at
    session.add(delivery)
    session.add(trigger)
    return TriggerEventRun(delivery=delivery, duplicate=False)


__all__ = [
    "TRIGGER_EVENT_FINGERPRINT_KEYS",
    "TriggerEventRun",
    "TriggerRateLimitedError",
    "admit_trigger_event",
    "canonical_payload_bytes",
    "locked_webhook_triggers",
    "start_trigger_event_run",
    "validate_trigger_inputs",
]
