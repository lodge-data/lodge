"""An agent-backed operation can open the files attached to its target.

A receipt's photo is cited as evidence for the receipt object. The agent asked
to read the receipt used to receive only the object's properties as text, so it
had nothing to read and reported nothing. The files cited as evidence for the
target are now attached to the run's conversation, which stages them under
``inputs/`` for ``run_python``, and the question names them.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.assets.edges import EmitterEnvelope
from backend.models.automation import AgentProjectAsset, WorkflowAgentTask
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.citations import record_citations
from backend.modules.lineage.service.types import (
    CITATION_EDGE_TYPE_EVIDENCE_FOR,
    CitationSource,
)
from backend.modules.ontology.operations import (
    agent_invocation,
    create_operation_run,
    create_operation_type,
)
from backend.tests.support.alert_seed_helpers import operational_facility_type

pytestmark = pytest.mark.unit


def _file(session: Session, project: Project, filename: str) -> FileAsset:
    row = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=filename,
        filename=filename,
        content_type="image/jpeg",
        size_bytes=3,
        blob_key=f"test/{uuid.uuid4()}/{filename}",
    )
    session.add(row)
    session.flush()
    return row


def _cite(
    session: Session,
    project: Project,
    target: Entity,
    source_kind,
    source_id,
    edge_type,
    *,
    prop: str = "media",
):
    record_citations(
        session,
        target_kind=AssetKind.ENTITY,
        target_id=target.id,
        target_locator={"property": prop},
        sources=[CitationSource(kind=source_kind, id=source_id, edge_type=edge_type)],
        emitter=EmitterEnvelope(emitter_kind="system"),
        tenant_id=project.tenant_id,
    )


def _invoke(session: Session, project: Project, actor_id, monkeypatch, target: Entity):
    operational_facility_type(session, project, name=target.entity_type)
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="reader",
        goal_prompt="Read the receipt.",
    )
    session.add(task)
    session.flush()
    operation = create_operation_type(
        session,
        project=project,
        name="read_receipt",
        display_name="Read the receipt",
        target_entity_type=target.entity_type,
        parameter_schema={"type": "object", "properties": {"total": {"type": "number"}}},
        allowed_source_states=["running"],
        resulting_state="stuck",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="agent_task",
        adapter_config={"agent_task_id": str(task.id)},
        actor_id=actor_id,
    )
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    seen: dict[str, Any] = {}

    def _fake_run_agent_task(_session, **kwargs):
        seen.update(kwargs)
        return {}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_runtime._run_agent_task",
        _fake_run_agent_task,
    )
    agent_invocation.invoke_agent_task_for_operation(
        session, run=run, operation_type=operation, sink=None
    )
    return seen


def test_the_targets_evidence_files_are_staged_for_the_agent(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="receipt",
        canonical_name="Hardware store receipt",
        properties={},
    )
    db_session.add(target)
    db_session.flush()
    photo = _file(db_session, project, "receipt-photo.jpg")
    unrelated = _file(db_session, project, "someone-elses.jpg")
    backing = _file(db_session, project, "vendor-contract.pdf")
    _cite(db_session, project, target, AssetKind.FILE, photo.id, CITATION_EDGE_TYPE_EVIDENCE_FOR)
    # Evidence for one property is not the object's media.
    _cite(
        db_session,
        project,
        target,
        AssetKind.FILE,
        backing.id,
        CITATION_EDGE_TYPE_EVIDENCE_FOR,
        prop="vendor_name",
    )

    seen = _invoke(db_session, project, admin_user.id, monkeypatch, target)

    attached = db_session.exec(
        select(AgentProjectAsset).where(
            AgentProjectAsset.conversation_id == seen["conversation"].id
        )
    ).all()
    assert [(a.asset_kind, a.asset_id) for a in attached] == [("file", photo.id)]
    assert unrelated.id not in {a.asset_id for a in attached}
    assert "staged under inputs/" in seen["question"]
    assert "receipt-photo.jpg" in seen["question"]


def test_an_object_without_evidence_files_asks_as_before(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="receipt",
        canonical_name="Receipt with no photo",
        properties={},
    )
    db_session.add(target)
    db_session.flush()

    seen = _invoke(db_session, project, admin_user.id, monkeypatch, target)

    assert "inputs/" not in seen["question"]
    assert (
        db_session.exec(
            select(AgentProjectAsset).where(
                AgentProjectAsset.conversation_id == seen["conversation"].id
            )
        ).first()
        is None
    )
