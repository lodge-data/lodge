"""Project-scoped delivery of an immutable reviewed provider record.

Two node kinds produce these writes: the "Write to a connected app" step, and
a notification step whose destination is Slack, which becomes a Slack
``Message`` create through the same governed writer.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    get_writer,
    project_connection,
    validate_write,
    write_preview,
    write_record,
    write_target,
)
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineWritebackEffect
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError

PAYLOAD_KEY = "connector_write"
SLACK_TARGET = {"connector_type": "slack", "record_type": "Message", "operation": "create"}


def validate_connector_write_config(session: Session, project: Any, config: dict) -> None:
    connector_type = str(config.get("connector_type") or "")
    try:
        write_target(
            connector_type, str(config.get("record_type") or ""), str(config.get("operation"))
        )
        project_connection(
            session,
            connector_id=config.get("connector_id"),
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type=connector_type,
        )
    except ConnectorWriteError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc
    if "record" in config and (not isinstance(config["record"], dict) or not config["record"]):
        raise ManagedPipelineValidationError("A connected-app write requires a record.")


def is_slack_notification(node_type: str, config: dict) -> bool:
    return node_type == "notification" and config.get("destination") == "slack"


def _slack_record(config: dict, payload: dict | None) -> dict:
    from backend.core.connectors.providers.slack.writeback import escape_text, is_channel_id
    from backend.modules.managed_pipelines.runtime.writeback_delivery import (
        render_payload_rows,
    )

    payload = payload or {}
    target = str(config.get("delivery_destination") or "").strip()
    artifact_url = str(payload.get("artifact_url") or "").strip()
    message = str(config.get("message_template") or "").strip() or (
        "A Lodge pipeline produced a new deliverable."
        if artifact_url
        else "A Lodge pipeline sent a notification."
    )
    # Upstream rows are data: escaped so a value cannot mention a channel or person.
    rows = escape_text(render_payload_rows(payload))
    text = "\n\n".join(part for part in (message, rows, artifact_url) if part)
    record: dict = {"channel" if is_channel_id(target) else "user": target, "text": text}
    copied = [
        str(item).strip() for item in config.get("copy_recipients") or [] if str(item).strip()
    ]
    if copied:
        record["copy"] = copied
    return record


def validate_slack_notification(session: Session, project: Any, config: dict) -> None:
    """A Slack notification step names a Slack connection and where the message goes."""
    if not str(config.get("delivery_destination") or "").strip():
        raise ManagedPipelineValidationError(
            "A Slack notification needs a channel ID, Slack user ID, or email."
        )
    validate_connector_write_config(
        session, project, {**SLACK_TARGET, "connector_id": config.get("connector_id")}
    )
    try:
        get_writer("slack").validate("Message", "create", _slack_record(config, None))
    except ConnectorWriteError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc


def writeback_spec(
    node_type: str,
    config: dict,
    rows: list[dict] | None,
    payload: dict | None = None,
    *,
    project: Any,
) -> dict:
    if is_slack_notification(node_type, config):
        record = _slack_record(config, payload)
        try:
            validate_write(get_writer("slack"), "Message", "create", record)
        except ConnectorWriteError as exc:
            raise ManagedPipelineValidationError(str(exc)) from exc
        # The Slack writer keys a message on the delivering effect (request_key);
        # the run node names the source for the receipt's record key.
        return {
            **SLACK_TARGET,
            "record": record,
            "record_key": str((payload or {}).get("run_node_id") or ""),
        }
    return _record_spec(config, rows, project=project)


def _record_spec(config: dict, rows: list[dict] | None, *, project: Any) -> dict:
    record = config.get("record")
    if record is None:
        if rows is None or len(rows) != 1:
            raise ManagedPipelineValidationError(
                "A connected-app write needs exactly one upstream record "
                "or an explicit record binding."
            )
        record = rows[0]
    key = config.get("record_key")
    if not isinstance(key, str) or not key.strip():
        raise ManagedPipelineValidationError("A connected-app write requires a stable record key.")
    from backend.core.db.session import get_session

    context = WriteContext(
        session_factory=get_session,
        connector_id=config["connector_id"],
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        background=True,
    )
    try:
        preview = write_preview(
            get_writer(config["connector_type"]),
            context,
            record_type=config["record_type"],
            operation=config["operation"],
            record=record,
        )
    except ConnectorWriteError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc
    spec = {
        "connector_type": config["connector_type"],
        "record_type": config["record_type"],
        "operation": config["operation"],
        "record": record,
        "record_key": key,
    }
    # What a reviewer needs to see before approving, such as a credit cost.
    return {**spec, "preview": preview} if preview is not None else spec


def send_connector_write(
    session: Session, *, effect: ManagedPipelineWritebackEffect, now: datetime
) -> None:
    from backend.core.db.session import get_session
    from backend.core.policies.project_policy import (
        ProjectPolicyOperation,
        enforce_project_policy,
    )

    if effect.target_id is None:
        raise ManagedPipelineValidationError("Connected-app write has no connection.")
    spec = effect.payload.get(PAYLOAD_KEY, {})
    run = session.get(ManagedPipelineRun, effect.run_id)
    actor_id = effect.approved_by or (run.actor_id if run else None)

    def check_policy() -> None:
        from backend.modules.managed_pipelines.runtime.outbound_access import require_effect_export

        require_effect_export(session, effect)
        enforce_project_policy(
            session,
            project_id=effect.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            actor_id=actor_id,
        )

    context = WriteContext(
        session_factory=get_session,
        connector_id=effect.target_id,
        project_id=effect.project_id,
        tenant_id=effect.tenant_id,
        actor_id=actor_id,
        background=effect.approved_by is None,
        before_write=check_policy,
    )
    try:
        writer = get_writer(spec["connector_type"])
        result = write_record(
            writer,
            context,
            record_type=spec["record_type"],
            operation=spec["operation"],
            record=spec["record"],
            key=writer.receipt_key(
                record_type=spec["record_type"],
                operation=spec["operation"],
                record=spec["record"],
                target_key=spec["record_key"],
                request_key=str(effect.id),
            ),
        )
    except Exception as exc:
        effect.status = "failed"
        effect.last_status_code = exc.status_code if isinstance(exc, ConnectorWriteError) else None
        effect.last_error = str(exc)
        return
    effect.result = {
        "connector_type": spec["connector_type"],
        "record_type": spec["record_type"],
        "record": result,
    }
    effect.status = "sent"
    effect.sent_at = now
    effect.last_error = None
