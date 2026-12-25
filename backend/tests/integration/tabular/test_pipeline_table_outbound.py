"""Outbound delivery refuses protected physical table rows, without partial sends."""

from unittest.mock import Mock

import pytest

from backend.models.pipelines import ManagedPipelineWritebackEffect
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.runtime import writeback
from backend.tests.integration.tabular.test_selected_table_stream import _operation_rule
from backend.tests.integration.tabular.test_selected_table_stream import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_selected_table_stream import (
    copied_world as copied_world,
)
from backend.tests.integration.tabular.test_selected_table_stream import (
    field_schema as field_schema,
)
from backend.tests.integration.tabular.test_selected_table_stream import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_selected_table_stream import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_selected_table_stream import (
    world as world,
)
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = pytest.mark.integration


def test_delivery_requires_every_authenticated_table_row(copied_world, monkeypatch):
    w = copied_world
    _operation_rule(w, monkeypatch, "export")
    w.grant(w.f.first, w.f.second)
    send = Mock()
    monkeypatch.setattr(writeback, "send_email", send)
    with w.as_viewer() as viewer:
        session = viewer.session
        project = session.get(Project, w.f.project)
        current = _persist_notification_run(session, project, config={})
        from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot
        from backend.modules.managed_pipelines.runtime.snapshot_capture import table_evidence

        references = [{"asset_kind": "datatable", "asset_id": str(w.table_id)}]
        reads, exports = table_evidence(session, project, project.owner_id, references)
        payload = capture_snapshot(
            session,
            project,
            current,
            {"source_refs": references},
            actor_id=project.owner_id,
            sources=references,
            parents=[],
            purpose="effect",
            table_read_tuples=reads,
            table_export_tuples=exports,
        )
        effect = ManagedPipelineWritebackEffect(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=current.definition_id,
            run_id=current.run_id,
            run_node_id=current.id,
            node_key=current.node_key,
            target_kind="email",
            status="approved",
            effect_key=str(current.id),
            payload=payload,
        )
        session.add(effect)
        session.commit()
        w.grant(w.f.first)
        result = writeback.dispatch_approved_effects(session)
        assert result.failed == 1 and result.sent == 0
        send.assert_not_called()
        assert "cannot export" in effect.last_error
        identity = effect.id
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as viewer:
        effect = viewer.session.get(ManagedPipelineWritebackEffect, identity)
        assert effect is not None
        effect.status = "approved"
        viewer.session.add(effect)
        viewer.session.commit()

        def sent(session, *, effect, now):
            effect.status = "sent"

        monkeypatch.setattr(writeback, "send_email", sent)
        result = writeback.dispatch_approved_effects(viewer.session)
        assert result.sent == 1 and result.failed == 0
