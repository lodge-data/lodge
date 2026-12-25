from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import select

from backend.models.pipelines.runs import (
    ManagedPipelineRunNode,
    ManagedPipelineWritebackEffect,
)
from backend.modules.assets import AssetKind
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.managed_pipelines.datatable_materialization_runtime import (
    dispatch_datatable_materialization_node,
)
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.writeback import (
    _target,
    _upstream_deliverable,
    approve_effect,
    cancel_effect,
    dispatch_writeback_node,
    retry_effect,
)
from backend.modules.managed_pipelines.runtime.writeback_delivery import (
    effect_payload,
    email_spec,
    send_email,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.tests.support.pipeline_writebacks import _persist_notification_run


def _effect(status: str = "pending_review") -> ManagedPipelineWritebackEffect:
    return ManagedPipelineWritebackEffect(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        run_node_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        effect_key="node:document_workspace:artifact",
        status=status,
        target_kind="webhook_subscription",
        target_id=uuid.uuid4(),
        artifact_kind="document_workspace",
        artifact_id=uuid.uuid4(),
        payload={},
    )


def test_approve_pending_writeback(db_session) -> None:
    effect = _effect()
    actor_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    approve_effect(db_session, effect=effect, actor_id=actor_id, now=now)

    assert effect.status == "approved"
    assert effect.approved_by == actor_id
    assert effect.approved_at == now


def test_cancel_terminal_writeback_rejected(db_session) -> None:
    effect = _effect("sent")

    with pytest.raises(ManagedPipelineValidationError):
        cancel_effect(db_session, effect=effect, actor_id=uuid.uuid4())


def test_retry_failed_writeback_resets_to_approved(db_session) -> None:
    effect = _effect("failed")
    effect.last_error = "timeout"
    effect.last_status_code = 503

    retry_effect(db_session, effect=effect)

    assert effect.status == "approved"
    assert effect.last_error is None
    assert effect.last_status_code is None


def test_writeback_accepts_generated_document_outputs(project) -> None:
    document_id = uuid.uuid4()
    upstream = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="draft_report",
        node_type="function_run",
        output_assets=[
            {
                "asset_kind": AssetKind.DOCUMENT.value,
                "asset_id": str(document_id),
                "display_name": "Weekly report.docx",
            }
        ],
    )
    node = ExecutionNode(
        node_key="send_report",
        node_type="notification",
        config={"upstream_node_key": "draft_report"},
        dependencies=[],
        enabled=True,
    )

    artifact, rows = _upstream_deliverable(
        node, {"draft_report": upstream}, artifact_required=False
    )
    payload = effect_payload(project=project, run_node=upstream, artifact=artifact)

    assert rows is None
    assert artifact == {
        "asset_kind": AssetKind.DOCUMENT.value,
        "asset_id": str(document_id),
    }
    assert payload["artifact_kind"] == AssetKind.DOCUMENT.value
    assert payload["artifact_url"].endswith(f"/projects/{project.id}/documents/{document_id}")


def test_writeback_accepts_datatable_outputs(project) -> None:
    table_id = uuid.uuid4()
    upstream = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="stream_analytics",
        node_type="stream_analytics",
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(table_id),
                "display_name": "Stream anomaly events",
            }
        ],
    )
    node = ExecutionNode(
        node_key="alert_me",
        node_type="notification",
        config={"upstream_node_key": "stream_analytics", "destination": "in_app"},
        dependencies=[],
        enabled=True,
    )

    artifact, rows = _upstream_deliverable(
        node, {"stream_analytics": upstream}, artifact_required=False
    )
    payload = effect_payload(project=project, run_node=upstream, artifact=artifact)

    assert rows is None
    assert artifact == {
        "asset_kind": AssetKind.DATATABLE.value,
        "asset_id": str(table_id),
    }
    assert payload["artifact_kind"] == AssetKind.DATATABLE.value
    assert payload["artifact_url"].endswith(f"/projects/{project.id}/tables/{table_id}")


def test_notification_without_external_channel_targets_in_app_notification() -> None:
    node = ExecutionNode(
        node_key="alert_me",
        node_type="notification",
        config={"destination": "in_app"},
        dependencies=[],
        enabled=True,
    )

    assert _target(node) == ("notification", None)


def _email_node(config: dict | None = None) -> ExecutionNode:
    return ExecutionNode(
        node_key="mail_out",
        node_type="notification",
        config={
            "destination": "email",
            "delivery_destination": "recipient@example.com",
            "from_address": "sender@example.com",
            "subject": "Deliverable ready",
            "message_template": "Your scheduled report is ready.",
            **(config or {}),
        },
        dependencies=[],
        enabled=True,
    )


def test_notification_email_destination_targets_email() -> None:
    node = _email_node()

    assert _target(node) == ("email", None)
    spec = email_spec(node)
    assert spec == {
        "to": "recipient@example.com",
        "from_address": "sender@example.com",
        "subject": "Deliverable ready",
        "message": "Your scheduled report is ready.",
    }


def test_send_email_writeback_marks_sent_and_records_provider_id(db_session, monkeypatch) -> None:
    effect = _effect("sending")
    effect.target_kind = "email"
    effect.target_id = None
    effect.payload = {
        "artifact_url": "https://lodge.example/projects/p/documents/d",
        "email": email_spec(_email_node()),
    }
    now = datetime.now(timezone.utc)
    calls: list[dict] = []

    def _fake_send(session, **kwargs):
        calls.append(kwargs)
        return {
            "provider": "resend",
            "provider_message_id": "resend-message-9",
            "status_code": 200,
            "to": [kwargs["to"]],
            "subject": kwargs["subject"],
        }

    monkeypatch.setattr(
        "backend.modules.communications.email_sender.send_tenant_email",
        _fake_send,
    )

    send_email(db_session, effect=effect, now=now)

    assert effect.status == "sent"
    assert effect.sent_at == now
    assert effect.last_status_code == 200
    assert effect.last_error is None
    assert effect.payload["email"]["provider_message_id"] == "resend-message-9"
    assert calls[0]["tenant_id"] == effect.tenant_id
    assert calls[0]["to"] == "recipient@example.com"
    assert calls[0]["from_address"] == "sender@example.com"
    assert calls[0]["subject"] == "Deliverable ready"
    assert "Your scheduled report is ready." in calls[0]["text"]
    assert "https://lodge.example/projects/p/documents/d" in calls[0]["text"]


def test_send_email_writeback_failure_records_categorical_error(db_session, monkeypatch) -> None:
    effect = _effect("sending")
    effect.target_kind = "email"
    effect.target_id = None
    effect.payload = {
        "artifact_url": "https://lodge.example/projects/p/documents/d",
        "email": email_spec(_email_node()),
    }

    def _fake_send(session, **kwargs):
        raise EmailDeliveryError("tenant secret 'resend.api_key' is not configured")

    monkeypatch.setattr(
        "backend.modules.communications.email_sender.send_tenant_email",
        _fake_send,
    )

    send_email(db_session, effect=effect, now=datetime.now(timezone.utc))

    assert effect.status == "failed"
    assert effect.last_error == "tenant secret 'resend.api_key' is not configured"
    assert effect.sent_at is None


def test_send_email_writeback_without_spec_fails() -> None:
    effect = _effect("sending")
    effect.target_kind = "email"
    effect.payload = {"artifact_url": "https://lodge.example/x"}

    send_email(None, effect=effect, now=datetime.now(timezone.utc))

    assert effect.status == "failed"
    assert "email spec" in (effect.last_error or "")


def test_materialize_upstream_passes_through_datatable_outputs(project) -> None:
    class NoopSession:
        def add(self, _obj) -> None:
            return None

        def flush(self) -> None:
            return None

    run_id = uuid.uuid4()
    definition_id = uuid.uuid4()
    table_id = uuid.uuid4()
    upstream = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run_id,
        definition_id=definition_id,
        project_id=project.id,
        node_key="stream_analytics",
        node_type="stream_analytics",
        status="succeeded",
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(table_id),
                "display_name": "Stream analytics signals",
                "row_count": 7,
            }
        ],
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run_id,
        definition_id=definition_id,
        project_id=project.id,
        node_key="review_tables",
        node_type="datatable_materialization",
    )
    definition_node = ExecutionNode(
        node_key="review_tables",
        node_type="datatable_materialization",
        config={},
        dependencies=[{"node_key": "stream_analytics"}],
        enabled=True,
    )

    dispatch_datatable_materialization_node(
        NoopSession(),
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={"stream_analytics": upstream, "review_tables": run_node},
        actor_id=None,
        now=datetime.now(timezone.utc),
    )

    assert run_node.status == "succeeded"
    assert run_node.counts["materialized_tables"] == 1
    assert run_node.output_assets == [
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(table_id),
            "display_name": "Stream analytics signals",
            "row_count": 7,
            "preview_truncated": False,
            "role": "datatable_materialization",
        }
    ]


def test_standalone_notification_resolves_no_artifact() -> None:
    node = ExecutionNode(
        node_key="nightly_alert",
        node_type="notification",
        config={"destination": "in_app", "message_template": "All systems nominal."},
        dependencies=[],
        enabled=True,
    )

    # A notification/alert with no upstream is a valid standalone root: it
    # resolves to no artifact rather than raising.
    assert _upstream_deliverable(node, {}, artifact_required=False) == (None, None)


def test_standalone_payload_omits_artifact_fields(project) -> None:
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="nightly_alert",
        node_type="notification",
    )

    payload = effect_payload(project=project, run_node=run_node, artifact=None)

    assert payload["node_key"] == "nightly_alert"
    assert "artifact_kind" not in payload
    assert "artifact_id" not in payload
    assert "artifact_url" not in payload


def test_external_webhook_still_requires_upstream() -> None:
    node = ExecutionNode(
        node_key="ping_downstream",
        node_type="external_webhook",
        config={"webhook_subscription_id": str(uuid.uuid4())},
        dependencies=[],
        enabled=True,
    )

    # External webhooks are data-writebacks whose event is built around the
    # produced artifact, so a missing upstream is still an error.
    with pytest.raises(ManagedPipelineValidationError):
        _upstream_deliverable(node, {}, artifact_required=True)


def test_notification_accepts_ontology_query_rows_bundle(project) -> None:
    upstream = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="load_approved_messages",
        node_type="ontology_query",
        output_assets=[
            {
                "asset_kind": "primitive_asset_bundle",
                "role": "ontology_entities",
                "rows": [
                    {"name": "Packet A", "state": "approved"},
                    {"name": "Packet B", "state": "approved"},
                    "not-a-row",
                ],
                "row_count": 3,
            }
        ],
    )
    node = ExecutionNode(
        node_key="send_approved_email",
        node_type="notification",
        config={"upstream_node_key": "load_approved_messages", "destination": "email"},
        dependencies=[],
        enabled=True,
    )

    artifact, rows = _upstream_deliverable(
        node, {"load_approved_messages": upstream}, artifact_required=False
    )

    assert artifact is None
    assert rows == [
        {"name": "Packet A", "state": "approved"},
        {"name": "Packet B", "state": "approved"},
    ]


def test_webhook_rejects_rows_only_upstream(project) -> None:
    upstream = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="load_approved_messages",
        node_type="ontology_query",
        output_assets=[
            {
                "asset_kind": "primitive_asset_bundle",
                "role": "ontology_entities",
                "rows": [{"name": "Packet A"}],
                "row_count": 1,
            }
        ],
    )
    node = ExecutionNode(
        node_key="ping_downstream",
        node_type="external_webhook",
        config={
            "webhook_subscription_id": str(uuid.uuid4()),
            "upstream_node_key": "load_approved_messages",
        },
        dependencies=[],
        enabled=True,
    )

    # External webhooks are built around a concrete artifact; an inline
    # rows bundle is not a deliverable for them.
    with pytest.raises(ManagedPipelineValidationError):
        _upstream_deliverable(node, {"load_approved_messages": upstream}, artifact_required=True)


def test_notification_rows_bound_fails_loudly(project) -> None:
    from backend.modules.managed_pipelines.runtime.writeback import NOTIFICATION_ROWS_MAX

    upstream = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="load_everything",
        node_type="ontology_query",
        output_assets=[
            {
                "asset_kind": "primitive_asset_bundle",
                "role": "ontology_entities",
                "rows": [{"n": i} for i in range(NOTIFICATION_ROWS_MAX + 1)],
                "row_count": NOTIFICATION_ROWS_MAX + 1,
            }
        ],
    )
    node = ExecutionNode(
        node_key="send_digest",
        node_type="notification",
        config={"upstream_node_key": "load_everything", "destination": "email"},
        dependencies=[],
        enabled=True,
    )

    # Oversized row sets are rejected loudly, never silently truncated.
    with pytest.raises(ManagedPipelineValidationError, match="notification bound"):
        _upstream_deliverable(node, {"load_everything": upstream}, artifact_required=False)


def test_standalone_email_notification_dispatch_persists_null_artifact(db_session, project) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        config = {
            "destination": "email",
            "delivery_destination": "ops@example.com",
            "from_address": "alerts@example.com",
            "subject": "Nightly heartbeat",
            "message_template": "All systems nominal.",
            "review_required": False,
        }
        run_node = _persist_notification_run(db_session, project, config=config)
        definition_node = ExecutionNode(
            node_key="nightly_alert",
            node_type="notification",
            config=config,
            dependencies=[],
            enabled=True,
        )

        dispatch_writeback_node(
            db_session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes={"nightly_alert": run_node},
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        db_session.commit()

        effect = db_session.scalars(
            select(ManagedPipelineWritebackEffect).where(
                ManagedPipelineWritebackEffect.run_node_id == run_node.id
            )
        ).first()

        assert effect is not None
        assert effect.target_kind == "email"
        assert effect.artifact_kind is None
        assert effect.artifact_id is None
        assert effect.status == "approved"
        assert "artifact_url" not in effect.payload
        assert effect.payload["email"]["subject"] == "Nightly heartbeat"
        assert effect.payload["email"]["message"] == "All systems nominal."


def test_send_email_standalone_alert_delivers_without_artifact_link(
    db_session, monkeypatch
) -> None:
    effect = _effect("sending")
    effect.target_kind = "email"
    effect.target_id = None
    effect.artifact_kind = None
    effect.artifact_id = None
    effect.payload = {"email": email_spec(_email_node())}
    now = datetime.now(timezone.utc)
    calls: list[dict] = []

    def _fake_send(session, **kwargs):
        calls.append(kwargs)
        return {
            "provider": "resend",
            "provider_message_id": "resend-standalone-1",
            "status_code": 200,
            "to": [kwargs["to"]],
            "subject": kwargs["subject"],
        }

    monkeypatch.setattr(
        "backend.modules.communications.email_sender.send_tenant_email",
        _fake_send,
    )

    send_email(db_session, effect=effect, now=now)

    assert effect.status == "sent"
    assert calls[0]["to"] == "recipient@example.com"
    assert calls[0]["subject"] == "Deliverable ready"
    # No upstream deliverable -> the body is exactly the configured message,
    # with no artifact link appended.
    assert calls[0]["text"] == "Your scheduled report is ready."
    assert "http" not in calls[0]["text"]


def test_send_email_renders_upstream_rows_into_body(db_session, monkeypatch) -> None:
    effect = _effect("sending")
    effect.target_kind = "email"
    effect.target_id = None
    effect.artifact_kind = None
    effect.artifact_id = None
    effect.payload = {
        "email": email_spec(_email_node()),
        "rows": [
            {"name": "Packet A", "state": "approved"},
            {"name": "Packet B", "state": "approved"},
        ],
        "row_count": 2,
    }
    now = datetime.now(timezone.utc)
    calls: list[dict] = []

    def _fake_send(session, **kwargs):
        calls.append(kwargs)
        return {
            "provider": "resend",
            "provider_message_id": "resend-rows-1",
            "status_code": 200,
            "to": [kwargs["to"]],
            "subject": kwargs["subject"],
        }

    monkeypatch.setattr(
        "backend.modules.communications.email_sender.send_tenant_email",
        _fake_send,
    )

    send_email(db_session, effect=effect, now=now)

    assert effect.status == "sent"
    text = calls[0]["text"]
    assert text.startswith("Your scheduled report is ready.")
    assert "2 result row(s):" in text
    assert '"name": "Packet A"' in text
    assert '"name": "Packet B"' in text
