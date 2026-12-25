"""Execution adapters for ontology operation runs."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.authority import (
    run_write_authority,
)
from backend.modules.ontology.operations.email_payload import (
    resolve_acting_user_id,
    resolve_email_payload,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)


def execute_adapter(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    """Run the operation type's execution adapter."""
    adapter = operation_type.execution_adapter
    if adapter == "noop":
        return {"adapter": "noop", "target_entity_id": str(target.id)}
    if adapter == "notification":
        return _execute_notification_adapter(session, operation_type=operation_type, run=run)
    if adapter == "connector_write":
        from backend.modules.ontology.operations.connector_write import enqueue

        return enqueue(session, operation_type=operation_type, run=run)
    if adapter == "webhook":
        return _execute_webhook_adapter(session, operation_type=operation_type, run=run)
    if adapter == "email":
        return _execute_email_adapter(session, operation_type=operation_type, run=run)
    if adapter == "function":
        from backend.modules.ontology.operations.function_adapter import (
            execute_function_adapter,
        )

        return execute_function_adapter(
            session, operation_type=operation_type, run=run, target=target
        )
    if adapter == "agent_task":
        from backend.modules.ontology.operations.agent_adapter import (
            enqueue_agent_task_adapter,
        )

        return enqueue_agent_task_adapter(
            session, operation_type=operation_type, run=run, target=target
        )
    if adapter == "model_inference":
        from backend.modules.ontology.operations.model_inference import (
            enqueue_model_inference,
        )

        return enqueue_model_inference(
            session, operation_type=operation_type, run=run, target=target
        )
    if adapter == "media_comparison":
        from backend.modules.ontology.operations.media_comparison import (
            enqueue_media_comparison,
        )

        return enqueue_media_comparison(
            session, operation_type=operation_type, run=run, target=target
        )
    if adapter == "observation_identity_correction":
        from backend.modules.ontology.operations.observation_identity_correction import (
            enqueue_observation_identity_correction,
        )

        return enqueue_observation_identity_correction(
            session,
            operation_type=operation_type,
            run=run,
            target=target,
        )
    if adapter == "resource_task":
        from backend.modules.ontology.operations.resource_task import (
            enqueue_resource_task,
        )

        return enqueue_resource_task(session, operation_type=operation_type, run=run, target=target)
    if adapter == "route_planning":
        from backend.modules.ontology.operations.route_planning import (
            enqueue_route_planning,
        )

        return enqueue_route_planning(
            session, operation_type=operation_type, run=run, target=target
        )
    raise OperationValidationError(f"unsupported execution adapter {adapter!r}")


def _execute_notification_adapter(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
) -> dict[str, Any]:
    from backend.models.communications.notifications import (
        Notification,
        notification_event_fields,
    )
    from backend.modules.events.bus import build_domain_event, publish_and_persist
    from backend.modules.ontology.operations.event_payload import operation_event_payload

    config = operation_type.adapter_config or {}
    user_id = config.get("user_id")
    if not user_id:
        return {"adapter": "notification", "delivered": False, "reason": "no user_id configured"}
    try:
        user_uuid = uuid.UUID(str(user_id))
    except ValueError as exc:
        raise OperationValidationError("notification adapter user_id is invalid") from exc
    event = publish_and_persist(
        session,
        build_domain_event(
            actor_id=run.executed_by,
            verb="ontology.operation.executed",
            asset_kind="entity",
            asset_id=run.target_entity_id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            payload=operation_event_payload(run, operation_type),
        ),
    )
    notification = Notification(
        **notification_event_fields(event), user_id=user_uuid, delivery="in_app"
    )
    session.add(notification)
    session.flush()
    return {
        "adapter": "notification",
        "delivered": True,
        "notification_id": str(notification.id),
        "event_id": str(event.id),
    }


def _execute_webhook_adapter(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
) -> dict[str, Any]:
    from backend.models.communications.webhook_subscriptions import WebhookSubscription
    from backend.modules.webhooks.dispatcher_security import (
        _canonical_body,
        _send_url_is_safe,
        _sign,
    )
    from backend.modules.webhooks.dispatcher_types import HttpxPoster
    from backend.modules.webhooks.service import decrypt_secret

    webhook_id = operation_type.adapter_config.get("webhook_subscription_id")
    if not webhook_id:
        raise OperationValidationError("webhook adapter requires webhook_subscription_id")
    try:
        webhook_uuid = uuid.UUID(str(webhook_id))
    except ValueError as exc:
        raise OperationValidationError("webhook_subscription_id is invalid") from exc
    subscription = session.get(WebhookSubscription, webhook_uuid)
    if (
        subscription is None
        or not subscription.enabled
        or subscription.tenant_id != run.tenant_id
        or (subscription.project_id is not None and subscription.project_id != run.project_id)
    ):
        raise OperationPolicyError("webhook subscription is unavailable")
    if not _send_url_is_safe(subscription.url):
        raise OperationPolicyError("webhook url resolves to private/loopback/link-local")

    payload = {
        "source": "lodge",
        "event": "ontology.operation.executed",
        "project_id": str(run.project_id),
        "operation_run_id": str(run.id),
        "operation_type_id": str(operation_type.id),
        "operation": operation_type.name,
        "target_entity_id": str(run.target_entity_id),
        "parameters": run.parameters,
        "adapter_payload": operation_type.adapter_config.get("payload") or {},
    }
    canonical = _canonical_body(payload)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Lodge-Ontology-Operations/1.0",
        "X-Lodge-Operation-Run-Id": str(run.id),
        "X-Lodge-Timestamp": _utcnow().isoformat(),
        "X-Lodge-Signature": _sign(canonical, decrypt_secret(subscription.secret)),
    }
    outcome = HttpxPoster().post(
        subscription.url,
        raw_body=canonical,
        json_body=payload,
        headers=headers,
        timeout_seconds=10.0,
    )
    if outcome.status_code is None or outcome.status_code < 200 or outcome.status_code >= 300:
        raise OperationValidationError(
            outcome.error or f"webhook dispatch failed with status {outcome.status_code}"
        )
    subscription.last_delivered_at = _utcnow()
    subscription.last_error = None
    session.add(subscription)
    return {
        "adapter": "webhook",
        "delivered": True,
        "status_code": outcome.status_code,
        "webhook_subscription_id": str(subscription.id),
        "operation_run_id": str(run.id),
    }


def _execute_email_adapter(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
) -> dict[str, Any]:
    """Send ONE email - to one or many recipients - through the configured provider.

    The payload (recipients, subject, body) is resolved and validated by
    :func:`resolve_email_payload`; this function only delivers it. An explicit
    provider selects Resend, tenant SMTP, or a project Gmail OAuth connector.
    Without one, the approving user's personal provider wins, then the tenant
    Resend default. Credentials come from encrypted per-user or tenant stores,
    never adapter config.

    A branch run uses the same provider and delivery path as Main. Branches are
    isolated project checkouts, not an alternate execution mode.
    """
    from backend.modules.communications.email_sender import EmailDeliveryError
    from backend.modules.communications.user_email_identity import (
        send_user_or_tenant_email,
    )

    config = operation_type.adapter_config or {}
    payload = resolve_email_payload(session, operation_type=operation_type, run=run)
    reply_to = str(config.get("reply_to") or "").strip() or None
    if payload.provider == "gmail":
        # Gmail sends AS the connected account: no from_address knob.
        # reply_to still applies when configured on the adapter.
        from backend.modules.communications.gmail_sender import send_gmail_email

        try:
            result = send_gmail_email(
                session,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                connector_id=payload.gmail_connector_id,
                actor_id=resolve_acting_user_id(run),
                to=payload.recipient_addresses,
                subject=payload.subject,
                text=payload.body_text,
                html=payload.body_html,
                reply_to=reply_to,
            )
        except EmailDeliveryError as exc:
            raise OperationValidationError(str(exc)) from exc
    else:
        try:
            result = send_user_or_tenant_email(
                session,
                user_id=resolve_acting_user_id(run),
                tenant_id=run.tenant_id,
                requested_provider=payload.provider,
                from_address=str(config.get("from_address") or "").strip() or None,
                reply_to=reply_to,
                to=payload.recipient_addresses,
                subject=payload.subject,
                text=payload.body_text,
                html=payload.body_html,
            )
        except EmailDeliveryError as exc:
            raise OperationValidationError(str(exc)) from exc
    # Fold the sent record onto the Outreach draft itself: a SENT draft carries
    # its own provider_message_id + sent_at instead of spawning a separate
    # email_touch entity. The draft's own transition to the ``sent`` state is
    # handled by the operation's resulting_state; only the delivery fields (known
    # solely after the provider call) are recorded here. The draft row is
    # already attributed to this run by the
    # send-audit effect that ran moments earlier, so this rides on that lineage.
    target = session.get(Entity, run.target_entity_id)
    if target is not None:
        # Action-owned: these are the record that a real message left the
        # building. Written into ``properties`` directly they were purgeable by
        # the next materialization cleanup, which would erase the evidence of a
        # send while leaving the draft in ``sent``.
        from backend.modules.assets import AssetKind
        from backend.modules.ontology.entity_profiles.ownership import (
            apply_action_writeback,
        )
        from backend.modules.ontology.projection.contract import (
            complete_projection_run,
            start_projection_run,
        )

        # The adapter runs after the effect schema, so it has no envelope in
        # scope and opens its own. Delivery fields are provenance-bearing like
        # any other action write: they are the record that a real message left
        # the building.
        projection_run, envelope = start_projection_run(
            session,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
            source_asset_id=run.id,
            source_locator={
                "kind": "ontology_operation_email_delivery",
                "operation_run_id": str(run.id),
            },
            trigger_kind="ontology_operation",
            projector_id="ontology_operation:email_delivery",
            write_scope=f"ontology_operation_email:{run.id}",
            actor_id=run.executed_by,
        )
        apply_action_writeback(
            session,
            target,
            authority=run_write_authority(session, run),
            properties={
                "provider_message_id": result.get("provider_message_id"),
                # Present for Gmail; Resend has no thread concept, so a reply
                # to a Resend send cannot be correlated this way.
                "provider_thread_id": result.get("provider_thread_id"),
                "sent_at": _utcnow().isoformat(),
            },
            actor_id=run.executed_by or run.approved_by or run.proposed_by,
            operation_run_id=run.id,
            projection_envelope=envelope,
        )
        complete_projection_run(session, projection_run)
    return {
        "adapter": "email",
        "provider": payload.provider,
        "delivered": True,
        "operation_run_id": str(run.id),
        **result,
    }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)
