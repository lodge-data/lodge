"""An agent-backed operation links the documents it read to its run.

The run already ``produces`` the entities its effects create. Without an edge
from the documents the agent read to the run, an entity's upstream lineage
stopped at the run and never reached a source. Reads are taken from the
conversation's read ledger, the one record every content-returning read tool
writes, so these tests drive the real read tools inside the real agent-task
runtime and assert the lineage a caller then sees.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.agent.run_python.session_storage import SESSION_ROOT_ENV
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.automation import WorkflowAgentTask
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.agent_task_read_lineage import (
    READ_EDGE_TYPE,
    AgentReadScope,
    record_agent_read_lineage,
    recording_agent_reads,
)
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.agent_execution import execute_operation_agent_task
from backend.tests.api.agent.conversation_test_helpers import auth_headers
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.support.asset_sharing_api import member, restrict
from backend.tests.support.operation_agent_reader import _install_reading_agent

_EFFECTS: dict[str, Any] = {
    "version": 1,
    "effects": [
        {
            "kind": "create_entity",
            "ref": "finding",
            "entity_type": "vendor_finding",
            "canonical_name": {"parameter": "vendor_name"},
            "properties": {"vendor_name": {"parameter": "vendor_name"}},
        }
    ],
}


def _document(session: Session, project: Project, title: str, pages: list[list[int]]) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=3,
    )
    session.add(document)
    session.flush()
    for index, page in enumerate(pages):
        session.add(
            DocumentChunk(
                document_id=document.id,
                chunk_index=index,
                content=f"{title} chunk {index}",
                metadata_json={"page_numbers": page},
            )
        )
    session.flush()
    return document


def _agent_operation(session: Session, project: Project, actor_id: uuid.UUID):
    operational_facility_type(session, project, name="receipt")
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="vendor_finding",
            display_name="Vendor Finding",
        )
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="reader",
        goal_prompt="Read the receipt and report the vendor.",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="receipt",
        canonical_name="Hardware receipt",
        properties={},
    )
    session.add(task)
    session.add(target)
    session.flush()
    operation = create_operation_type(
        session,
        project=project,
        name="find_vendor",
        display_name="Find vendor",
        target_entity_type="receipt",
        parameter_schema={"type": "object", "properties": {"vendor_name": {"type": "string"}}},
        allowed_source_states=["running"],
        resulting_state="stuck",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="agent_task",
        adapter_config={"agent_task_id": str(task.id)},
        effect_schema=_EFFECTS,
        actor_id=actor_id,
    )
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    return operation, run


def _read_edges(session: Session, run_id: uuid.UUID) -> list[AssetEdge]:
    return list(
        session.exec(
            select(AssetEdge)
            .where(AssetEdge.downstream_kind == AssetKind.ONTOLOGY_OPERATION.value)
            .where(AssetEdge.downstream_id == run_id)
            .where(AssetEdge.edge_type == READ_EDGE_TYPE)
            .order_by(col(AssetEdge.created_at))
        ).all()
    )


@pytest.fixture
def agent_run_with_reads(
    db_session: Session, project: Project, admin_user: User, monkeypatch, tmp_path
):
    monkeypatch.setenv(SESSION_ROOT_ENV, str(tmp_path))
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    doc_a = _document(db_session, project, "receipt-scan.pdf", pages=[[1], [2], [3]])
    doc_b = _document(db_session, project, "vendor-contract.pdf", pages=[[1], [2], [5, 4]])
    doc_c = _document(db_session, project, "search-hit.pdf", pages=[[1]])
    _operation, run = _agent_operation(db_session, project, admin_user.id)
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()
    seen = _install_reading_agent(monkeypatch, db_session, project, doc_a, doc_b, doc_c)
    seen["run_id"] = run.id

    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(run)
    assert run.status == "succeeded", run.error
    assert seen["principal"].principal_id == str(admin_user.id)
    assert seen["tenant"] == project.tenant_id
    finding = db_session.exec(
        select(Entity)
        .where(Entity.project_id == project.id)
        .where(Entity.entity_type == "vendor_finding")
    ).one()
    return SimpleNamespace(
        run=run,
        finding=finding,
        doc_a=doc_a,
        doc_b=doc_b,
        doc_c=doc_c,
        conversation_id=seen["conversation_id"],
        seen=seen,
    )


def test_the_run_links_each_located_read_once(db_session: Session, agent_run_with_reads) -> None:
    ctx = agent_run_with_reads
    edges = _read_edges(db_session, ctx.run.id)

    assert {(edge.upstream_id, tuple(sorted((edge.locator or {}).items()))) for edge in edges} == {
        (ctx.doc_a.id, (("chunk_index", 1), ("page_number", 2))),
        # A chunk spanning pages 4-5 is located at the page it starts on.
        (ctx.doc_b.id, (("chunk_index", 2), ("page_number", 4))),
    }
    assert all(edge.upstream_kind == AssetKind.DOCUMENT.value for edge in edges)
    assert all(edge.conversation_id == ctx.conversation_id for edge in edges)
    # The run log says what was linked.
    assert ctx.run.result["agent_task"]["read_lineage"] == {"linked": 2, "truncated": False}


def test_a_search_hit_the_agent_never_opened_counts_for_coverage_only(
    db_session: Session, agent_run_with_reads
) -> None:
    from backend.core.agent.run_python.provenance_records import load_documents_read

    ctx = agent_run_with_reads
    assert str(ctx.doc_c.id) in load_documents_read(ctx.conversation_id)
    assert ctx.doc_c.id not in {edge.upstream_id for edge in _read_edges(db_session, ctx.run.id)}


def test_recording_again_adds_no_edges(
    db_session: Session, project: Project, admin_user: User, agent_run_with_reads
) -> None:
    ctx = agent_run_with_reads
    before = len(_read_edges(db_session, ctx.run.id))

    linked = record_agent_read_lineage(
        db_session,
        AgentReadScope(
            project_id=project.id,
            tenant_id=project.tenant_id,
            conversation_id=ctx.conversation_id,
            user_id=admin_user.id,
            model_id="test-model",
            operation_run_id=ctx.run.id,
        ),
    )
    db_session.commit()

    assert linked == 2
    assert len(_read_edges(db_session, ctx.run.id)) == before == 2


def test_entity_lineage_reaches_the_documents_through_the_run(
    admin_client: TestClient, agent_run_with_reads
) -> None:
    ctx = agent_run_with_reads
    res = admin_client.get(
        f"/api/assets/entity/{ctx.finding.id}/lineage",
        params={"direction": "upstream", "depth": 3},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    nodes = {node["id"]: node for node in body["nodes"]}
    for asset_id in (ctx.run.id, ctx.doc_a.id, ctx.doc_b.id):
        assert nodes[str(asset_id)]["accessible"] is True
    edges = {(e["upstream_id"], e["downstream_id"], e["edge_type"]) for e in body["edges"]}
    assert (str(ctx.run.id), str(ctx.finding.id), "produces") in edges
    assert (str(ctx.doc_a.id), str(ctx.run.id), READ_EDGE_TYPE) in edges
    assert (str(ctx.doc_b.id), str(ctx.run.id), READ_EDGE_TYPE) in edges


def test_a_document_the_caller_cannot_read_is_not_disclosed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    agent_run_with_reads,
) -> None:
    ctx = agent_run_with_reads
    document_a_id, document_b_id = ctx.doc_a.id, ctx.doc_b.id
    finding_id, run_id = ctx.finding.id, ctx.run.id
    member(db_session, project, normal_user)
    restrict(admin_client, db_session, project, "document", document_b_id)

    res = admin_client.get(
        f"/api/assets/entity/{finding_id}/lineage",
        params={"direction": "upstream", "depth": 3},
        headers=auth_headers(normal_user),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    nodes = {node["id"]: node for node in body["nodes"]}
    assert nodes[str(document_a_id)]["accessible"] is True
    assert nodes[str(run_id)]["accessible"] is True
    # A same-project sharing miss is withheld entirely, edge included: even
    # an opaque id would confirm the restricted document exists.
    assert str(document_b_id) not in nodes
    assert all(
        str(document_b_id) not in (e["upstream_id"], e["downstream_id"]) for e in body["edges"]
    )


def _conversation_scope(project: Project, admin_user: User, ctx) -> AgentReadScope:
    return AgentReadScope(
        project_id=project.id,
        tenant_id=project.tenant_id,
        conversation_id=ctx.conversation_id,
        user_id=admin_user.id,
        model_id="test-model",
    )


def _conversation_edges(db_session: Session, conversation_id: uuid.UUID) -> list[AssetEdge]:
    with Session(db_session.get_bind()) as fresh:
        return list(
            fresh.exec(
                select(AssetEdge)
                .where(AssetEdge.downstream_kind == AssetKind.CONVERSATION.value)
                .where(AssetEdge.downstream_id == conversation_id)
                .where(AssetEdge.edge_type == READ_EDGE_TYPE)
            ).all()
        )


class _WorkerInterrupt(BaseException):
    """Stands in for dramatiq's Interrupt, which is a BaseException."""


def test_a_failed_pipeline_run_records_its_reads_in_their_own_session(
    db_session: Session, project: Project, admin_user: User, agent_run_with_reads
) -> None:
    """Pipeline agent tasks have no operation run; their durable asset is the
    conversation. The edges are written and committed by a session of their
    own, never the run's, so the failed run's rollback cannot discard them and
    the run's own error still propagates. (The test harness shares one
    connection, so independence is asserted on the writing session.)"""
    ctx = agent_run_with_reads
    commits: list[Session] = []

    class _CountingSession(Session):
        def commit(self) -> None:
            commits.append(self)
            super().commit()

    with pytest.raises(RuntimeError, match="provider outage"):
        with recording_agent_reads(
            lambda: _CountingSession(db_session.get_bind()),
            _conversation_scope(project, admin_user, ctx),
        ):
            raise RuntimeError("provider outage")

    assert len(commits) == 1 and commits[0] is not db_session
    assert not db_session.new
    edges = _conversation_edges(db_session, ctx.conversation_id)
    assert {edge.upstream_id for edge in edges} == {ctx.doc_a.id, ctx.doc_b.id}


def test_a_worker_interrupt_skips_read_lineage(
    db_session: Session, project: Project, admin_user: User, agent_run_with_reads
) -> None:
    ctx = agent_run_with_reads

    def session_factory() -> Session:
        return Session(db_session.get_bind())

    with pytest.raises(_WorkerInterrupt):
        with recording_agent_reads(session_factory, _conversation_scope(project, admin_user, ctx)):
            raise _WorkerInterrupt()

    assert _conversation_edges(db_session, ctx.conversation_id) == []


def test_a_lineage_failure_never_fails_the_run(
    db_session: Session, project: Project, admin_user: User, agent_run_with_reads, monkeypatch
) -> None:
    ctx = agent_run_with_reads

    def broken(*_args, **_kwargs):
        raise ValueError("edge rejected")

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_read_lineage.record_agent_read_lineage",
        broken,
    )
    with recording_agent_reads(
        lambda: Session(db_session.get_bind()), _conversation_scope(project, admin_user, ctx)
    ) as outcome:
        pass

    assert outcome.as_dict() == {"linked": 0, "truncated": False, "error": "ValueError"}


def test_read_edges_per_run_are_capped_and_the_cut_is_recorded(
    db_session: Session, project: Project, admin_user: User, agent_run_with_reads, monkeypatch
) -> None:
    ctx = agent_run_with_reads
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_read_lineage.MAX_READ_EDGES_PER_RUN", 1
    )
    with recording_agent_reads(
        lambda: Session(db_session.get_bind()), _conversation_scope(project, admin_user, ctx)
    ) as outcome:
        pass

    assert outcome.as_dict() == {"linked": 1, "truncated": True}
    assert len(_conversation_edges(db_session, ctx.conversation_id)) == 1
