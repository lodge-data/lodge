"""Enums and constants for managed pipeline models."""

from __future__ import annotations

from enum import StrEnum


class ManagedPipelineNodeType(StrEnum):
    CONNECTOR_SYNC = "connector_sync"
    DATATABLE_MATERIALIZATION = "datatable_materialization"
    TRANSFORM_RUN = "transform_run"
    MODEL_PREDICT = "model_predict"
    MODEL_TRAIN = "model_train"
    FUNCTION_RUN = "function_run"
    ONTOLOGY_QUERY = "ontology_query"
    AGENT_RUN = "agent_run"
    STREAM_ANALYTICS = "stream_analytics"
    GEOCODE = "geocode"
    WEB_ENRICH = "web_enrich"
    QUALITY_CHECK = "quality_check"
    NOTIFICATION = "notification"
    EXTERNAL_WEBHOOK = "external_webhook"
    CONNECTOR_WRITE = "connector_write"
    PROPERTY_WRITEBACK = "property_writeback"
    VIDEO_ANNOTATIONS = "video_annotations"


class ManagedPipelineTriggerType(StrEnum):
    MANUAL = "manual"
    INTERVAL = "interval"
    CRON = "cron"
    CONNECTOR_COMPLETION = "connector_completion"
    UPSTREAM_MATERIALIZATION = "upstream_materialization"
    WEBHOOK = "webhook"
    STREAM = "stream"
    BACKFILL = "backfill"
    #: Runs when a connection the pipeline syncs receives webhook events.
    CONNECTOR_EVENT = "connector_event"


class ManagedPipelineRunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    # A run parked at a mid-chain approval gate. NOT terminal and NOT finalized:
    # ``advance_pipeline_run`` resumes it once the gate's operations are decided.
    # See ``_run_state.TERMINAL_RUN_STATUSES`` (deliberately excludes this) and
    # the operation-run approval resume path.
    AWAITING_APPROVAL = "awaiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class ManagedPipelineBackfillStatus(StrEnum):
    REQUESTED = "requested"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class ManagedPipelineWritebackStatus(StrEnum):
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    POISONED = "poisoned"
    CANCELLED = "cancelled"


PIPELINE_NODE_TYPES = tuple(node_type.value for node_type in ManagedPipelineNodeType)
PIPELINE_TRIGGER_TYPES = tuple(trigger_type.value for trigger_type in ManagedPipelineTriggerType)
PIPELINE_RUN_STATUSES = tuple(status.value for status in ManagedPipelineRunStatus)
PIPELINE_BACKFILL_STATUSES = tuple(status.value for status in ManagedPipelineBackfillStatus)
PIPELINE_WRITEBACK_STATUSES = tuple(status.value for status in ManagedPipelineWritebackStatus)


class ManagedPipelineRunEventKind(StrEnum):
    """Kinds of events appended to ``managed_pipeline_run_events``.

    The names follow ``<scope>.<verb>``. New verbs can be added without
    a migration as long as they fit the existing 32-char column cap;
    they should still match this enum so the activity log renderer
    knows how to format them.
    """

    RUN_STARTED = "run.started"
    RUN_SUCCEEDED = "run.succeeded"
    RUN_FAILED = "run.failed"
    RUN_BLOCKED = "run.blocked"
    RUN_CANCELLED = "run.cancelled"
    NODE_STARTED = "node.started"
    NODE_SUCCEEDED = "node.succeeded"
    NODE_FAILED = "node.failed"
    NODE_BLOCKED = "node.blocked"
    NODE_SKIPPED = "node.skipped"
    NODE_CANCELLED = "node.cancelled"
    NODE_PROGRESS = "node.progress"
