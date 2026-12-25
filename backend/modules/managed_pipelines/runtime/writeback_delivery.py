"""Per-target delivery senders for managed-pipeline writeback effects.

Each sender takes an effect in ``sending`` state, performs the outbound
call for its target kind, and stamps the effect's terminal status plus
diagnostics. The orchestration (attempt counting, poison thresholds,
commit cadence) stays in :mod:`.writeback`.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlmodel import Session

import backend.modules.managed_pipelines.graph.execution as _execution_graph
from backend.core.wopi.origin import public_origin
from backend.models.communications.alert_channels import AlertChannel
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.pipelines import (
    ManagedPipelineRunNode,
    ManagedPipelineWritebackEffect,
    ManagedPipelineWritebackStatus,
)
from backend.models.projects.projects import Project
from backend.modules.alerting.http_poster import default_poster as default_alert_poster
from backend.modules.alerting.service import decrypt_token
from backend.modules.assets import AssetKind
from backend.modules.webhooks.dispatcher_security import (
    _canonical_body,
    _send_url_is_safe,
    _sign,
)
from backend.modules.webhooks.dispatcher_types import _RETRYABLE_4XX, HttpPoster
from backend.modules.webhooks.service import decrypt_secret


def effect_payload(
    *,
    project: Project,
    run_node: ManagedPipelineRunNode,
    artifact: Optional[dict[str, str]],
) -> dict[str, Any]:
    """The event body every writeback effect carries, with its deliverable's link."""
    payload: dict[str, Any] = {
        "source": "lodge",
        "event": "managed_pipeline.writeback",
        "project_id": str(project.id),
        "run_id": str(run_node.run_id),
        "run_node_id": str(run_node.id),
        "node_key": run_node.node_key,
    }
    if artifact is None:
        return payload
    if artifact["asset_kind"] == AssetKind.DOCUMENT_WORKSPACE.value:
        path = f"document-workspaces/{artifact['asset_id']}"
    elif artifact["asset_kind"] == AssetKind.DOCUMENT.value:
        path = f"documents/{artifact['asset_id']}"
    elif artifact["asset_kind"] == AssetKind.FILE.value:
        path = f"files/{artifact['asset_id']}"
    elif artifact["asset_kind"] == AssetKind.DATATABLE.value:
        path = f"tables/{artifact['asset_id']}"
    else:
        path = f"assets/{artifact['asset_kind']}/{artifact['asset_id']}"
    payload["artifact_kind"] = artifact["asset_kind"]
    payload["artifact_id"] = artifact["asset_id"]
    payload["artifact_url"] = f"{public_origin()}/projects/{project.id}/{path}"
    return payload


def send_alert_channel(
    session: Session,
    *,
    effect: ManagedPipelineWritebackEffect,
    now: datetime,
) -> None:
    if effect.target_id is None:
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = "missing alert channel"
        return
    channel = session.get(AlertChannel, effect.target_id)
    if channel is None or not channel.enabled or channel.tenant_id != effect.tenant_id:
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = "alert channel unavailable"
        return
    headers = {"Content-Type": "application/json"}
    if channel.auth_token_encrypted:
        token = decrypt_token(channel.auth_token_encrypted)
        header = channel.auth_header_name or "Authorization"
        headers[header] = f"Bearer {token}" if header == "Authorization" else token
    status_code, error = default_alert_poster().post(
        channel.url,
        json_body=effect.payload,
        headers=headers,
        timeout=10.0,
    )
    effect.last_status_code = status_code
    effect.last_error = error
    if status_code is not None and 200 <= status_code < 300:
        effect.status = ManagedPipelineWritebackStatus.SENT.value
        effect.sent_at = now
    else:
        effect.status = ManagedPipelineWritebackStatus.FAILED.value


def send_webhook_subscription(
    session: Session,
    *,
    effect: ManagedPipelineWritebackEffect,
    poster: HttpPoster,
    now: datetime,
) -> None:
    if effect.target_id is None:
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = "missing webhook subscription"
        return
    subscription = session.get(WebhookSubscription, effect.target_id)
    if (
        subscription is None
        or not subscription.enabled
        or subscription.tenant_id != effect.tenant_id
        or (subscription.project_id is not None and subscription.project_id != effect.project_id)
    ):
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = "webhook subscription unavailable"
        return
    if not _send_url_is_safe(subscription.url):
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = "url resolves to private/loopback/link-local"
        return
    canonical = _canonical_body(effect.payload)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Lodge-Pipeline-Writebacks/1.0",
        "X-Lodge-Writeback-Id": str(effect.id),
        "X-Lodge-Timestamp": now.isoformat(),
        "X-Lodge-Signature": _sign(canonical, decrypt_secret(subscription.secret)),
    }
    outcome = poster.post(
        subscription.url,
        raw_body=canonical,
        json_body=effect.payload,
        headers=headers,
        timeout_seconds=10.0,
    )
    effect.last_status_code = outcome.status_code
    effect.last_error = outcome.error
    if outcome.status_code is not None and 200 <= outcome.status_code < 300:
        effect.status = ManagedPipelineWritebackStatus.SENT.value
        effect.sent_at = now
        subscription.last_delivered_at = now
        subscription.last_error = None
        session.add(subscription)
    elif (
        outcome.status_code is not None
        and 400 <= outcome.status_code < 500
        and outcome.status_code not in _RETRYABLE_4XX
    ):
        effect.status = ManagedPipelineWritebackStatus.POISONED.value
    else:
        effect.status = ManagedPipelineWritebackStatus.FAILED.value


def email_spec(definition_node: _execution_graph.ExecutionNode) -> dict[str, Any]:
    """Send parameters for an email-destination notification node,
    captured on the effect payload at queue time so approval reviews the
    exact message that will go out."""
    config = definition_node.config
    spec: dict[str, Any] = {
        "to": str(config.get("delivery_destination") or "").strip(),
        "from_address": str(config.get("from_address") or "").strip(),
        "subject": str(config.get("subject") or "").strip() or "Lodge pipeline notification",
        "message": str(config.get("message_template") or "").strip(),
    }
    reply_to = str(config.get("reply_to") or "").strip()
    if reply_to:
        spec["reply_to"] = reply_to
    # Delivery provider is part of the reviewed spec: "resend" (default),
    # "gmail" (send AS the project's connected Gmail account; optional
    # connector_id disambiguates when several are connected), or "smtp"
    # (the tenant's smtp.* secrets — e.g. a Gmail App Password).
    provider = str(config.get("provider") or "").strip().lower()
    if provider:
        spec["provider"] = provider
    connector_id = str(config.get("connector_id") or "").strip()
    if connector_id:
        spec["connector_id"] = connector_id
    return spec


def render_payload_rows(payload: dict[str, Any]) -> str:
    """Render upstream query rows into a plain-text email section.

    Rows come from an inline primitive bundle (e.g. an ontology_query
    upstream) captured on the effect payload at queue time. They are
    already bounded by the producing node's query limit, so the whole
    set is rendered; each row is one compact JSON line.
    """
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows:
        return ""
    lines = [f"{len(rows)} result row(s):"]
    for row in rows:
        if isinstance(row, dict):
            lines.append(json.dumps(row, default=str, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines)


def send_email(
    session: Session,
    *,
    effect: ManagedPipelineWritebackEffect,
    now: datetime,
) -> None:
    """Deliver an email writeback through the spec's provider.

    ``spec.provider`` selects the path: ``"resend"`` (default; the
    tenant's ``resend.api_key`` secret) or ``"gmail"`` (send AS the
    project's connected Gmail connector account) — the same two
    integrations the ontology operation email adapter sends through.
    """
    from backend.modules.communications.email_sender import (
        EMAIL_PROVIDERS,
        EmailDeliveryError,
    )
    from backend.modules.communications.gmail_sender import send_gmail_email
    from backend.modules.communications.user_email_identity import (
        send_user_or_tenant_email,
    )

    payload = effect.payload if isinstance(effect.payload, dict) else {}
    spec = payload.get("email")
    if not isinstance(spec, dict):
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = "email writeback payload is missing its email spec"
        return
    message = str(spec.get("message") or "").strip()
    artifact_url = str(payload.get("artifact_url") or "").strip()
    # A standalone alert has no upstream deliverable to link; send just the
    # configured message. Only fall back to the deliverable-oriented default
    # body when an artifact is actually attached.
    default_body = (
        "A Lodge pipeline produced a new deliverable."
        if artifact_url
        else "A Lodge pipeline sent a notification."
    )
    text = "\n\n".join(
        part
        for part in (
            message or default_body,
            render_payload_rows(payload),
            artifact_url,
        )
        if part
    )
    reply_to = spec.get("reply_to")
    configured_provider = str(spec.get("provider") or "").strip().lower()
    provider = configured_provider or None
    try:
        if provider == "gmail":
            raw_connector_id = str(spec.get("connector_id") or "").strip()
            result = send_gmail_email(
                session,
                tenant_id=effect.tenant_id,
                project_id=effect.project_id,
                connector_id=(uuid.UUID(raw_connector_id) if raw_connector_id else None),
                actor_id=effect.approved_by,
                to=spec.get("to"),
                subject=str(spec.get("subject") or ""),
                text=text,
                reply_to=str(reply_to) if reply_to else None,
            )
        elif provider is None or provider in {"resend", "smtp"}:
            result = send_user_or_tenant_email(
                session,
                user_id=effect.approved_by,
                tenant_id=effect.tenant_id,
                requested_provider=provider,
                from_address=str(spec.get("from_address") or "").strip() or None,
                reply_to=str(reply_to).strip() if reply_to else None,
                to=spec.get("to"),
                subject=str(spec.get("subject") or ""),
                text=text,
            )
        else:
            raise EmailDeliveryError(
                f"email provider must be one of {EMAIL_PROVIDERS}, got {provider!r}"
            )
    except (EmailDeliveryError, ValueError) as exc:
        effect.status = ManagedPipelineWritebackStatus.FAILED.value
        effect.last_error = str(exc)
        return
    effect.last_status_code = result["status_code"]
    effect.last_error = None
    effect.status = ManagedPipelineWritebackStatus.SENT.value
    effect.sent_at = now
    if result.get("provider_message_id"):
        effect.payload = {
            **payload,
            "email": {**spec, "provider_message_id": result["provider_message_id"]},
        }


__all__ = [
    "effect_payload",
    "email_spec",
    "render_payload_rows",
    "send_alert_channel",
    "send_email",
    "send_webhook_subscription",
]
