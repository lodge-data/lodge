"""Executable notification and webhook writeback nodes for managed pipelines."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.models.communications.notifications import notification_event_fields
from backend.models.pipelines import (
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineWritebackEffect,
    ManagedPipelineWritebackStatus,
)
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event
from backend.modules.managed_pipelines.runtime.writeback_delivery import (
    send_alert_channel,
    send_email,
    send_webhook_subscription,
)
from backend.modules.managed_pipelines.runtime.writeback_effects import _get_or_create_effect
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.typed_io import (
    PRIMITIVE_ASSET_BUNDLE,
    UPSTREAM_KEY,
    WRITEBACK_DELIVERABLE_KINDS,
)
from backend.modules.notifications.dispatch import persist_person_owned_notifications
from backend.modules.permissions.recipients import project_principals_with_capability
from backend.modules.webhooks.dispatcher_types import (
    MAX_SEND_ATTEMPTS,
    HttpPoster,
    HttpxPoster,
)

# Upper bound on inline rows a notification effect may carry. Matches the
# ontology query's default limit; larger result sets belong in a table
# deliverable, not an email body / alert payload / effect JSON column.
NOTIFICATION_ROWS_MAX = 1_000


@dataclass
class WritebackDispatchResult:
    considered: int = 0
    attempted: int = 0
    sent: int = 0
    failed: int = 0
    poisoned: int = 0


def dispatch_writeback_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    target_kind, target_id = _target(definition_node)
    # A notification/alert (email / in_app notification / alert_channel) is
    # self-contained and may run standalone with no attached deliverable. An
    # external webhook is a data-writeback whose event is built around the
    # produced artifact, so it still requires an upstream deliverable.
    artifact, rows = _upstream_deliverable(
        definition_node,
        run_nodes,
        artifact_required=target_kind == "webhook_subscription",
    )
    from backend.modules.managed_pipelines.runtime.outbound_access import (
        require_export_sources,
        source_references,
    )

    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("Pipeline run is unavailable")
    references = source_references(session, run, definition_node, run_nodes)
    require_export_sources(session, project, run, references)
    status = (
        ManagedPipelineWritebackStatus.PENDING_REVIEW.value
        if bool(definition_node.config.get("review_required", True))
        else ManagedPipelineWritebackStatus.APPROVED.value
    )
    effect = _get_or_create_effect(
        session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        target_kind=target_kind,
        target_id=target_id,
        artifact=artifact,
        rows=rows,
        status=status,
        references=references,
    )
    if effect.status == ManagedPipelineWritebackStatus.PENDING_REVIEW.value:
        _notify_approvers(session, project=project, effect=effect, actor_id=actor_id)
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={"phase": "queued", "writeback_effects": 1},
        output_assets=[
            {
                "asset_kind": "managed_pipeline_writeback_effect",
                "asset_id": str(effect.id),
                "role": "writeback_effect",
                "status": effect.status,
                "artifact_kind": effect.artifact_kind,
                "artifact_id": (
                    str(effect.artifact_id) if effect.artifact_id is not None else None
                ),
            }
        ],
    )
    session.add(run_node)


def approve_effect(
    session: Session,
    *,
    effect: ManagedPipelineWritebackEffect,
    actor_id: uuid.UUID,
    now: Optional[datetime] = None,
) -> ManagedPipelineWritebackEffect:
    if effect.target_kind == "connector_write":
        session.refresh(effect, with_for_update=True)
    if effect.status != ManagedPipelineWritebackStatus.PENDING_REVIEW.value:
        raise ManagedPipelineValidationError("writeback is not pending review")
    current = now or datetime.now(timezone.utc)
    effect.status = ManagedPipelineWritebackStatus.APPROVED.value
    effect.approved_by = actor_id
    effect.approved_at = current
    session.add(effect)
    return effect


def cancel_effect(
    session: Session,
    *,
    effect: ManagedPipelineWritebackEffect,
    actor_id: uuid.UUID,
    now: Optional[datetime] = None,
) -> ManagedPipelineWritebackEffect:
    if effect.target_kind == "connector_write":
        session.refresh(effect, with_for_update=True)
    if effect.status in {
        ManagedPipelineWritebackStatus.SENT.value,
        ManagedPipelineWritebackStatus.CANCELLED.value,
    }:
        raise ManagedPipelineValidationError("writeback is already terminal")
    current = now or datetime.now(timezone.utc)
    effect.status = ManagedPipelineWritebackStatus.CANCELLED.value
    effect.cancelled_by = actor_id
    effect.cancelled_at = current
    session.add(effect)
    return effect


def retry_effect(
    session: Session,
    *,
    effect: ManagedPipelineWritebackEffect,
) -> ManagedPipelineWritebackEffect:
    if effect.target_kind == "connector_write":
        session.refresh(effect, with_for_update=True)
    if effect.status not in {
        ManagedPipelineWritebackStatus.FAILED.value,
        ManagedPipelineWritebackStatus.POISONED.value,
    }:
        raise ManagedPipelineValidationError("only failed writebacks can be retried")
    effect.status = ManagedPipelineWritebackStatus.APPROVED.value
    effect.last_error = None
    effect.last_status_code = None
    session.add(effect)
    return effect


def dispatch_approved_effects(
    session: Session,
    *,
    webhook_poster: Optional[HttpPoster] = None,
    now: Optional[datetime] = None,
    limit: int = 100,
) -> WritebackDispatchResult:
    current = now or datetime.now(timezone.utc)
    poster = webhook_poster or HttpxPoster()
    effects = list(
        session.scalars(
            select(ManagedPipelineWritebackEffect)
            .where(
                ManagedPipelineWritebackEffect.status
                == ManagedPipelineWritebackStatus.APPROVED.value
            )
            .order_by(col(ManagedPipelineWritebackEffect.updated_at).asc())
            .limit(limit)
        )
    )
    result = WritebackDispatchResult(considered=len(effects))
    for effect in effects:
        if effect.target_kind == "connector_write":
            session.refresh(effect, with_for_update=True)
            if effect.status != ManagedPipelineWritebackStatus.APPROVED.value:
                session.commit()
                continue
        if effect.attempt_count >= MAX_SEND_ATTEMPTS:
            effect.status = ManagedPipelineWritebackStatus.POISONED.value
            session.add(effect)
            result.poisoned += 1
            continue
        result.attempted += 1
        _attempt_effect(session, effect=effect, webhook_poster=poster, now=current)
        if effect.status == ManagedPipelineWritebackStatus.SENT.value:
            result.sent += 1
        else:
            result.failed += 1
        session.commit()
    return result


def _attempt_effect(
    session: Session,
    *,
    effect: ManagedPipelineWritebackEffect,
    webhook_poster: HttpPoster,
    now: datetime,
) -> None:
    from backend.modules.managed_pipelines.runtime.outbound_access import require_effect_export

    try:
        require_effect_export(session, effect)
    except ManagedPipelineValidationError as exc:
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = str(exc)
        session.add(effect)
        return
    effect.status = ManagedPipelineWritebackStatus.SENDING.value
    effect.attempt_count += 1
    session.add(effect)
    session.flush()
    if effect.target_kind == "alert_channel":
        send_alert_channel(session, effect=effect, now=now)
    elif effect.target_kind == "webhook_subscription":
        send_webhook_subscription(session, effect=effect, poster=webhook_poster, now=now)
    elif effect.target_kind == "connector_write":
        from backend.modules.managed_pipelines.runtime.connector_writeback import (
            send_connector_write,
        )

        send_connector_write(session, effect=effect, now=now)
    elif effect.target_kind == "email":
        send_email(session, effect=effect, now=now)
    elif effect.target_kind == "notification":
        effect.status = ManagedPipelineWritebackStatus.SENT.value
        effect.sent_at = now
    else:
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = f"unsupported target_kind {effect.target_kind!r}"
    if (
        effect.status == ManagedPipelineWritebackStatus.FAILED.value
        and effect.attempt_count >= MAX_SEND_ATTEMPTS
    ):
        effect.status = ManagedPipelineWritebackStatus.POISONED.value
    session.add(effect)


def _target(definition_node: _execution_graph.ExecutionNode) -> tuple[str, Optional[uuid.UUID]]:
    if definition_node.node_type == "notification":
        destination = str(definition_node.config.get("destination") or "").strip()
        if destination == "email":
            return "email", None
        if destination == "slack":
            return "connector_write", uuid.UUID(str(definition_node.config["connector_id"]))
        channel_id = definition_node.config.get("channel_id")
        if channel_id:
            return "alert_channel", uuid.UUID(str(channel_id))
        return "notification", None
    if definition_node.node_type == "connector_write":
        return "connector_write", uuid.UUID(str(definition_node.config["connector_id"]))
    if definition_node.node_type == "external_webhook":
        webhook_id = definition_node.config.get("webhook_subscription_id")
        return "webhook_subscription", uuid.UUID(str(webhook_id)) if webhook_id else None
    raise ManagedPipelineValidationError(f"node {definition_node.node_type!r} is not a writeback")


def _upstream_deliverable(
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    artifact_required: bool,
) -> tuple[Optional[dict[str, str]], Optional[list[dict[str, Any]]]]:
    """Resolve the artifact and/or inline rows produced by this node's upstream.

    Returns ``(None, None)`` when the node has no upstream at all and
    ``artifact_required`` is ``False`` (a standalone notification/alert root
    that sends its configured message with no attachment). When an upstream IS
    wired, it must yield a supported artifact or an inline primitive bundle
    (e.g. ontology_query rows), otherwise the node is genuinely misconfigured
    and we raise. When ``artifact_required`` is ``True`` (data-writebacks
    built around the artifact, e.g. external webhooks), a missing upstream or
    a rows-only upstream is an error.
    """
    upstream_key = str(definition_node.config.get(UPSTREAM_KEY) or "").strip()
    if not upstream_key:
        upstreams = [str(dep.get("node_key")) for dep in definition_node.dependencies or []]
        upstream_key = upstreams[0] if upstreams else ""
    if not upstream_key:
        if artifact_required:
            raise ManagedPipelineValidationError("writeback node requires upstream_node_key")
        return None, None
    upstream = run_nodes.get(upstream_key)
    if upstream is None:
        raise ManagedPipelineValidationError("writeback upstream node was not found")
    supported = {kind for kind, _ in WRITEBACK_DELIVERABLE_KINDS}
    artifact: Optional[dict[str, str]] = None
    rows: Optional[list[dict[str, Any]]] = None
    for asset in upstream.output_assets or []:
        if not isinstance(asset, dict):
            continue
        if artifact is None and asset.get("asset_kind") in supported and asset.get("asset_id"):
            artifact = {
                "asset_kind": str(asset["asset_kind"]),
                "asset_id": str(asset["asset_id"]),
            }
        elif rows is None and asset.get("asset_kind") == PRIMITIVE_ASSET_BUNDLE:
            asset_rows = asset.get("rows")
            if isinstance(asset_rows, list):
                rows = [row for row in asset_rows if isinstance(row, dict)]
    if artifact_required:
        # External webhooks are built around a concrete artifact; inline rows
        # are neither a substitute nor an implicit payload extension.
        rows = None
    if rows is not None and len(rows) > NOTIFICATION_ROWS_MAX:
        # Bound at the input, loudly: a notification body/payload is not a
        # bulk data channel. Silent truncation would misrepresent the query
        # result, so the node fails with the fix spelled out instead.
        raise ManagedPipelineValidationError(
            f"notification upstream produced {len(rows)} rows, exceeding the "
            f"{NOTIFICATION_ROWS_MAX}-row notification bound; lower the upstream "
            "query limit or deliver the result as a table artifact instead"
        )
    if artifact is None and rows is None:
        raise ManagedPipelineValidationError("writeback upstream did not produce a deliverable")
    return artifact, rows


def _notify_approvers(
    session: Session,
    *,
    project: Project,
    effect: ManagedPipelineWritebackEffect,
    actor_id: Optional[uuid.UUID],
) -> None:
    event = build_domain_event(
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        verb="managed_pipeline.writeback.review_requested",
        asset_kind="managed_pipeline_writeback_effect",
        asset_id=effect.id,
        project_id=project.id,
        payload={
            "writeback_effect_id": str(effect.id),
            "run_id": str(effect.run_id),
            "artifact_kind": effect.artifact_kind,
            "artifact_id": (str(effect.artifact_id) if effect.artifact_id is not None else None),
            "artifact_url": effect.payload.get("artifact_url"),
        },
    )
    session.add(event)
    session.flush()
    rows = [
        {
            **notification_event_fields(event),
            "id": uuid.uuid4(),
            "tenant_id": project.tenant_id,
            "user_id": approver,
            "delivery": "in_app",
            "project_id": project.id,
            "asset_kind": "managed_pipeline_writeback_effect",
            "asset_id": effect.id,
        }
        for approver in sorted(_approver_ids(session, project))
        if approver != actor_id
    ]
    if rows:
        persist_person_owned_notifications(session, rows)


def _approver_ids(session: Session, project: Project) -> set[uuid.UUID]:
    """Who may approve this writeback.

    Asks for the CAPABILITY rather than filtering members on the role name
    "admin". Those were the same question only while the three built-in roles
    were the only grantable ones; a tenant-authored role holding
    `pipeline.writeback.approve` is an approver too, and a name filter could
    never see it. The helper folds in the project owner and filters inactive
    users, which the hand-rolled query did not.
    """
    return set(
        project_principals_with_capability(
            session,
            project_id=project.id,
            capability="pipeline.writeback.approve",
        )
    )


__all__ = [
    "WritebackDispatchResult",
    "approve_effect",
    "cancel_effect",
    "dispatch_approved_effects",
    "dispatch_writeback_node",
    "retry_effect",
]
