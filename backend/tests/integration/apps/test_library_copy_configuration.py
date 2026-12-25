"""Useful connector and pipeline copies preserve configuration without live execution."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.connectors.sources import SourceRegistry
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.modules.assets import AssetKind
from backend.modules.library import operations
from backend.modules.library.transfers.copy_configuration import clone_configuration
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("kind", [AssetKind.CONNECTOR, AssetKind.WORKFLOW_AUTOMATION])
def test_real_configuration_copy_is_independent_and_disables_live_credentials_and_schedules(
    monkeypatch,
    engine,
    owner_engine,
    access_fixture,
    kind,
):
    f = access_fixture
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="operator@example.test",
        display_name="Operator",
        tenant_id=f.tenant,
        is_admin=True,
    )
    schema = {
        "properties": {
            "host": {"type": "string"},
            "settings": {
                "properties": {
                    "database": {"type": "string"},
                    "password": {"x-lodge-secret": True},
                }
            },
        }
    }
    monkeypatch.setattr(
        SourceRegistry,
        "get",
        lambda name: SimpleNamespace(spec=lambda: SimpleNamespace(config_schema=schema)),
    )
    prompt = "Complete workflow instructions\n" * 5000
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE users SET is_admin=true WHERE id=CAST(:i AS uuid)"), {"i": user.user_id}
        )
        root = operations.project_root(owner, f.project)
        reports = operations.create_folder(owner, f.project, root, "Reports")
        if kind == AssetKind.CONNECTOR:
            source = ConnectorConfig(
                project_id=f.project,
                tenant_id=f.tenant,
                connector_type="configured-source",
                display_name="Source connector",
                credentials_encrypted="encrypted-source-credential",
                config_json={
                    "host": "database.internal",
                    "settings": {"database": "research", "password": "private"},
                },
                status="active",
                consecutive_failures=2,
                last_sync_summary={"runtime": "old output"},
            )
            owner.add(source)
            owner.flush()
        else:
            source = ManagedPipelineDefinition(
                project_id=f.project,
                tenant_id=f.tenant,
                name="Source workflow",
                workspace_kind="workflow_automation",
                active_version=4,
                triggers_enabled=True,
                owner_id=uuid.UUID(user.user_id),
                retry_policy={"max_attempts": 3},
                freshness_policy={"max_age_seconds": 600},
                output_folder_id=reports,
            )
            owner.add(source)
            owner.flush()
            owner.add_all(
                [
                    ManagedPipelineNode(
                        definition_id=source.id,
                        project_id=f.project,
                        tenant_id=f.tenant,
                        node_key="first",
                        node_type="agent_run",
                        display_name="First step",
                        config={"prompt": prompt, "output_folder_id": str(reports)},
                        position={"x": 42, "y": 10},
                        enabled=False,
                    ),
                    ManagedPipelineNode(
                        definition_id=source.id,
                        project_id=f.project,
                        tenant_id=f.tenant,
                        node_key="second",
                        node_type="agent_run",
                        display_name="Second step",
                        config={"prompt": "Use the complete first result"},
                        dependencies=[{"node_key": "first", "required": True}],
                        enabled=False,
                    ),
                    ManagedPipelineTrigger(
                        definition_id=source.id,
                        project_id=f.project,
                        tenant_id=f.tenant,
                        trigger_key="manual",
                        trigger_type="manual",
                        display_name="Run",
                        enabled=True,
                    ),
                    ManagedPipelineTrigger(
                        definition_id=source.id,
                        project_id=f.project,
                        tenant_id=f.tenant,
                        trigger_key="daily",
                        trigger_type="cron",
                        display_name="Daily",
                        config={"schedule": "0 9 * * *", "timezone": "UTC"},
                        enabled=True,
                    ),
                ]
            )
        source_id = source.id
        owner.commit()
    try:
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            library_folder_scope(root),
            Session(engine) as session,
        ):
            target, _ = clone_configuration(
                session, f.project, source_id, kind, user, uuid.uuid4(), lambda: None
            )
            assert target.id != source_id
            if kind == AssetKind.CONNECTOR:
                assert target.config_json == {
                    "host": "database.internal",
                    "settings": {"database": "research"},
                }
                assert target.credentials_encrypted == "" and target.account_id is None
                assert target.status == "disconnected"
                assert target.last_sync_summary is None
                assert target.consecutive_failures == 0
            else:
                assert target.active_version == 1 and target.triggers_enabled is False
                nodes = session.exec(
                    select(ManagedPipelineNode).where(
                        ManagedPipelineNode.definition_id == target.id
                    )
                ).all()
                by_key = {node.node_key: node for node in nodes}
                assert set(by_key) == {"first", "second"}
                assert by_key["first"].config["prompt"] == prompt
                # Output folders are not copied: the copy's outputs land beside it.
                assert target.output_folder_id is None
                assert "output_folder_id" not in by_key["first"].config
                assert by_key["first"].position == {"x": 42, "y": 10}
                assert by_key["second"].dependencies[0]["node_key"] == "first"
                triggers = session.exec(
                    select(ManagedPipelineTrigger).where(
                        ManagedPipelineTrigger.definition_id == target.id
                    )
                ).all()
                assert len(triggers) == 2 and all(
                    not trigger.enabled and trigger.next_fire_at is None for trigger in triggers
                )
                versions = session.exec(
                    select(ManagedPipelineDefinitionVersion).where(
                        ManagedPipelineDefinitionVersion.definition_id == target.id
                    )
                ).all()
                assert len(versions) == 1 and versions[0].version == 1
                assert versions[0].snapshot["nodes"][0]["config"]["prompt"] == prompt
            session.rollback()
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE users SET is_admin=false WHERE id=CAST(:i AS uuid)"),
                {"i": user.user_id},
            )
