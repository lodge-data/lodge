"""Managed-pipeline trigger configuration validation."""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jsonschema
from croniter import croniter  # type: ignore[import-untyped]
from sqlmodel import Session

from backend.core.connectors.jobs.scheduling import (
    MAX_SYNC_INTERVAL_MINUTES,
    MIN_SYNC_INTERVAL_MINUTES,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    PIPELINE_TRIGGER_TYPES,
    ManagedPipelineTriggerSpec,
    ManagedPipelineTriggerType,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.validation.refs import (
    ConfigShape,
    coerce_uuid,
    require_project_asset_ref,
    require_project_row,
    validate_config_shape,
)

_ASSET_KINDS = {
    "datatable",
    "entity_resolution",
    "ontology_mapping",
    "quality_rule",
    "spreadsheet",
    "transform",
}
_TRIGGER_CANVAS_CONFIG = frozenset(
    {"canvas_position", "start_node_keys", "system_default", "target_node_keys"}
)
_TRIGGER_CONFIG: dict[str, ConfigShape] = {
    ManagedPipelineTriggerType.MANUAL.value: ConfigShape(
        required=frozenset(), optional=_TRIGGER_CANVAS_CONFIG
    ),
    ManagedPipelineTriggerType.BACKFILL.value: ConfigShape(
        required=frozenset(), optional=_TRIGGER_CANVAS_CONFIG
    ),
    # connector_id is a legacy label on schedules stored before migration 0784;
    # it is accepted on unchanged rows and dropped (as start steps) on save.
    ManagedPipelineTriggerType.INTERVAL.value: ConfigShape(
        required=frozenset({"interval_minutes"}),
        optional=_TRIGGER_CANVAS_CONFIG | {"jitter_seconds", "connector_id"},
    ),
    ManagedPipelineTriggerType.CRON.value: ConfigShape(
        required=frozenset({"schedule"}),
        optional=_TRIGGER_CANVAS_CONFIG | {"timezone", "jitter_seconds", "connector_id"},
    ),
    ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value: ConfigShape(
        required=frozenset({"connector_id"}), optional=_TRIGGER_CANVAS_CONFIG
    ),
    ManagedPipelineTriggerType.CONNECTOR_EVENT.value: ConfigShape(
        required=frozenset({"connector_id"}), optional=_TRIGGER_CANVAS_CONFIG
    ),
    ManagedPipelineTriggerType.STREAM.value: ConfigShape(
        required=frozenset({"connector_id"}),
        # The live-window limits runs/streaming.py reads.
        optional=_TRIGGER_CANVAS_CONFIG
        | {"window_delay_seconds", "max_run_seconds", "max_windows"},
    ),
    ManagedPipelineTriggerType.UPSTREAM_MATERIALIZATION.value: ConfigShape(
        required=frozenset({"asset_kind", "asset_id"}), optional=_TRIGGER_CANVAS_CONFIG
    ),
    ManagedPipelineTriggerType.WEBHOOK.value: ConfigShape(
        required=frozenset({"payload_schema", "test_payload"}),
        optional=_TRIGGER_CANVAS_CONFIG | {"rate_limit_per_minute", "allow_app_runs"},
    ),
}


def validate_trigger_config(
    session: Session,
    project: Project,
    trigger: ManagedPipelineTriggerSpec,
    node_keys: set[str],
) -> None:
    if trigger.trigger_type not in PIPELINE_TRIGGER_TYPES:
        raise ManagedPipelineValidationError(f"trigger {trigger.trigger_key!r} has unknown type")
    config = trigger.config or {}
    validate_config_shape(
        label=f"trigger {trigger.trigger_key!r}",
        config=config,
        shape=_TRIGGER_CONFIG[trigger.trigger_type],
    )
    _validate_node_scope(trigger, config, node_keys)
    _validate_canvas_config(config)

    match trigger.trigger_type:
        case "interval":
            interval = config["interval_minutes"]
            if not isinstance(interval, int):
                raise ManagedPipelineValidationError("interval_minutes must be an integer")
            if interval < MIN_SYNC_INTERVAL_MINUTES or interval > MAX_SYNC_INTERVAL_MINUTES:
                raise ManagedPipelineValidationError(
                    "interval_minutes must be between "
                    f"{MIN_SYNC_INTERVAL_MINUTES} and {MAX_SYNC_INTERVAL_MINUTES}"
                )
        case "cron":
            _validate_cron_config(config)
        case "connector_completion" | "stream" | "connector_event":
            connector_id = coerce_uuid(config["connector_id"], "connector_id")
            require_project_row(session, ConnectorConfig, connector_id, project, "connector_id")
        case "upstream_materialization":
            asset_kind = str(config["asset_kind"])
            if asset_kind not in _ASSET_KINDS:
                raise ManagedPipelineValidationError(
                    f"asset_kind must be one of {sorted(_ASSET_KINDS)}"
                )
            require_project_asset_ref(
                session,
                asset_kind=asset_kind,
                asset_id=coerce_uuid(config["asset_id"], "asset_id"),
                project=project,
            )
        case "webhook":
            _validate_webhook_config(config)

    jitter = config.get("jitter_seconds")
    if jitter is not None and (not isinstance(jitter, int) or jitter < 0 or jitter > 3600):
        raise ManagedPipelineValidationError("jitter_seconds must be an integer from 0 to 3600")


def _validate_node_scope(
    trigger: ManagedPipelineTriggerSpec,
    config: dict,
    node_keys: set[str],
) -> None:
    target_node_keys = config.get("target_node_keys")
    start_node_keys = config.get("start_node_keys")
    if target_node_keys is not None and start_node_keys is not None:
        raise ManagedPipelineValidationError(
            "target_node_keys and start_node_keys cannot be used together"
        )
    for field_name, configured_keys in (
        ("target_node_keys", target_node_keys),
        ("start_node_keys", start_node_keys),
    ):
        if configured_keys is None:
            continue
        if not isinstance(configured_keys, list):
            raise ManagedPipelineValidationError(f"{field_name} must be a list")
        missing = sorted(str(key) for key in configured_keys if str(key) not in node_keys)
        if missing:
            raise ManagedPipelineValidationError(
                f"trigger {trigger.trigger_key!r} references unknown nodes: {missing}"
            )


def _validate_canvas_config(config: dict) -> None:
    position = config.get("canvas_position")
    if position is not None and (
        not isinstance(position, dict)
        or not all(
            isinstance(position.get(axis), (int, float))
            and not isinstance(position.get(axis), bool)
            for axis in ("x", "y")
        )
    ):
        raise ManagedPipelineValidationError("canvas_position must contain numeric x and y values")
    system_default = config.get("system_default")
    if system_default is not None and not isinstance(system_default, bool):
        raise ManagedPipelineValidationError("system_default must be a boolean")


def _validate_cron_config(config: dict) -> None:
    schedule = str(config["schedule"]).strip()
    if not croniter.is_valid(schedule):
        raise ManagedPipelineValidationError("schedule must be a valid cron expression")
    timezone = config.get("timezone")
    if timezone in (None, "", "UTC"):
        return
    try:
        ZoneInfo(str(timezone))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ManagedPipelineValidationError(
            f"timezone must be a valid IANA timezone (got {timezone!r})"
        ) from exc


def _validate_webhook_config(config: dict) -> None:
    if "allow_app_runs" in config and not isinstance(config["allow_app_runs"], bool):
        raise ManagedPipelineValidationError("allow_app_runs must be a boolean")
    payload_schema = config["payload_schema"]
    if not isinstance(payload_schema, dict) or payload_schema.get("type") != "object":
        raise ManagedPipelineValidationError("webhook payload_schema must be an object JSON schema")
    try:
        jsonschema.Draft202012Validator.check_schema(payload_schema)
    except jsonschema.SchemaError as exc:
        raise ManagedPipelineValidationError(
            f"webhook payload_schema is invalid: {exc.message}"
        ) from exc
    test_payload = config["test_payload"]
    if not isinstance(test_payload, dict):
        raise ManagedPipelineValidationError("webhook test_payload must be an object")
    try:
        jsonschema.validate(test_payload, payload_schema)
    except jsonschema.ValidationError as exc:
        raise ManagedPipelineValidationError(
            f"webhook test_payload does not match payload_schema: {exc.message}"
        ) from exc
    rate_limit = config.get("rate_limit_per_minute", 120)
    if isinstance(rate_limit, bool) or not isinstance(rate_limit, int):
        raise ManagedPipelineValidationError("rate_limit_per_minute must be an integer")
    if rate_limit < 1 or rate_limit > 10_000:
        raise ManagedPipelineValidationError("rate_limit_per_minute must be between 1 and 10000")


__all__ = ["validate_trigger_config"]
