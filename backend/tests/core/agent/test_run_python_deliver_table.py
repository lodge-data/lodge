"""``run_python`` ``deliver_table``: persist a session CSV as a governed DataTable.

This is the bridge that lets a graph-derived computation land as governed
data (which can then be mapped into an operational object type), instead of
being trapped as a read-only session export.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import provenance_emitted
from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.agent.run_python.tool import RunPythonTool
from backend.core.agent.shell_runtime.session import shell_workdir
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.unit


def _tool(db_session: Session, project: Project, user: User) -> RunPythonTool:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title="deliver_table test",
    )
    db_session.add(conversation)
    db_session.flush()

    @contextmanager
    def session_factory():
        yield db_session

    tool = RunPythonTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=user.id,
        auth_user=None,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-1",
            turn_index=1,
            user_id=user.id,
        )
    )
    return tool, conversation


def _write_session_csv(conversation: Conversation, filename: str, body: str) -> str:
    workdir = session_workdir(conversation.id)
    (workdir / "outputs").mkdir(parents=True, exist_ok=True)
    (workdir / "outputs" / filename).write_text(body)
    return f"outputs/{filename}"


def test_deliver_table_persists_governed_datatable(
    db_session: Session, project: Project, admin_user: User
) -> None:
    tool, conversation = _tool(db_session, project, admin_user)
    path = _write_session_csv(
        conversation,
        "exposure.csv",
        "entity_id,in_force_premium_usd,loss_ratio\na1,1000000,0.42\nb2,2500000,1.10\n",
    )

    result = asyncio.run(
        tool.execute(
            {
                "action": "deliver_table",
                "path": path,
                "display_name": "Counterparty Exposure",
                "role": "campaign_drafts",
            }
        )
    )

    assert "error" not in result, result
    assert result["render_hint"] == "datatable_materialized"
    assert result["row_count"] == 2
    assert "in_force_premium_usd" in result["columns"]

    table = db_session.exec(
        select(DataTable).where(col(DataTable.id) == uuid.UUID(result["datatable_id"]))
    ).one()
    assert table.project_id == project.id
    assert table.display_name == "Counterparty Exposure"
    assert int(table.row_count or 0) == 2
    attachment = db_session.exec(
        select(AgentProjectAsset)
        .where(AgentProjectAsset.conversation_id == conversation.id)
        .where(AgentProjectAsset.asset_kind == "datatable")
        .where(AgentProjectAsset.asset_id == table.id)
    ).one()
    assert attachment.metadata_json["role"] == "campaign_drafts"
    assert attachment.metadata_json["row_count"] == 2


def test_deliver_table_reads_a_file_created_by_shell_in_the_selected_branch(
    db_session: Session, project: Project, admin_user: User
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"shell-delivery-{uuid.uuid4().hex[:8]}",
    )
    db_session.add(branch)
    db_session.flush()

    with selected_branch_scope(branch.id):
        tool, conversation = _tool(db_session, project, admin_user)
        relative = "outputs/shell_observations.csv"
        shell_path = shell_workdir(conversation.id, str(branch.id)) / relative
        shell_path.parent.mkdir(parents=True, exist_ok=True)
        shell_path.write_text("person_id,location\np1,Chicago\n")

        result = asyncio.run(
            tool.execute(
                {
                    "action": "deliver_table",
                    "path": relative,
                    "display_name": "Shell observations",
                }
            )
        )

    assert "error" not in result, result
    assert result["row_count"] == 1


def test_deliver_table_refreshes_same_name_in_place(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Re-delivering the same display_name reuses the DataTable (same id) so a
    mapping re-materialized over it updates entities instead of duplicating."""
    tool, conversation = _tool(db_session, project, admin_user)
    first = asyncio.run(
        tool.execute(
            {
                "action": "deliver_table",
                "path": _write_session_csv(conversation, "v1.csv", "entity_id,premium\na1,100\n"),
                "display_name": "Exposure Facts",
            }
        )
    )
    second = asyncio.run(
        tool.execute(
            {
                "action": "deliver_table",
                "path": _write_session_csv(
                    conversation, "v2.csv", "entity_id,premium\na1,999\nb2,500\n"
                ),
                "display_name": "Exposure Facts",
            }
        )
    )

    assert first.get("replaced") is False
    assert second.get("replaced") is True
    assert second["datatable_id"] == first["datatable_id"]  # same table, refreshed
    assert second["row_count"] == 2

    tables = db_session.exec(
        select(DataTable)
        .where(col(DataTable.project_id) == project.id)
        .where(col(DataTable.display_name) == "Exposure Facts")
        .where(col(DataTable.archived_at).is_(None))
    ).all()
    assert len(tables) == 1  # not duplicated


def test_deliver_table_emits_generated_from_provenance(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The asset-write provenance contract rejects any non-read mutation with no
    lineage, so deliver_table must auto-record a generated_from edge -- otherwise
    a computed table cannot be persisted without hand-citing an unrelated asset."""
    tool, conversation = _tool(db_session, project, admin_user)
    path = _write_session_csv(
        conversation, "exposure.csv", "entity_id,premium\na1,1000000\nb2,2500000\n"
    )

    result = asyncio.run(
        tool.execute(
            {"action": "deliver_table", "path": path, "display_name": "Counterparty Exposure"}
        )
    )

    assert "error" not in result, result
    assert provenance_emitted(result), result
    refs = result["source_refs"]
    assert refs and refs[0]["kind"] == "datatable"
    assert refs[0]["id"] == result["datatable_id"]
    assert refs[0]["edge_type"] == "generated_from"

    edge = db_session.exec(
        select(AssetEdge)
        .where(col(AssetEdge.downstream_kind) == "datatable")
        .where(col(AssetEdge.downstream_id) == uuid.UUID(result["datatable_id"]))
        .where(col(AssetEdge.edge_type) == "generated_from")
    ).one()
    assert edge.upstream_kind == "conversation"
    assert edge.upstream_id == conversation.id


def test_deliver_table_threads_cited_upstream_sources(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """When the agent cites the source it aggregated from, that upstream lands as
    a citation edge so the computed facts trace back to governed data."""
    tool, conversation = _tool(db_session, project, admin_user)
    upstream = asyncio.run(
        tool.execute(
            {
                "action": "deliver_table",
                "path": _write_session_csv(conversation, "raw.csv", "entity_id,premium\na1,100\n"),
                "display_name": "Raw Premiums",
            }
        )
    )
    upstream_id = upstream["datatable_id"]

    derived = asyncio.run(
        tool.execute(
            {
                "action": "deliver_table",
                "path": _write_session_csv(conversation, "agg.csv", "entity_id,total\na1,100\n"),
                "display_name": "Aggregated Exposure",
                "source_refs": [{"kind": "datatable", "id": upstream_id}],
            }
        )
    )

    assert "error" not in derived, derived
    edge = db_session.exec(
        select(AssetEdge)
        .where(col(AssetEdge.downstream_id) == uuid.UUID(derived["datatable_id"]))
        .where(col(AssetEdge.upstream_id) == uuid.UUID(upstream_id))
        .where(col(AssetEdge.edge_type) == "cites")
    ).one()
    assert edge.upstream_kind == "datatable"


def test_deliver_table_requires_display_name(
    db_session: Session, project: Project, admin_user: User
) -> None:
    tool, conversation = _tool(db_session, project, admin_user)
    path = _write_session_csv(conversation, "x.csv", "a,b\n1,2\n")

    result = asyncio.run(tool.execute({"action": "deliver_table", "path": path}))

    assert "display_name" in result["error"]


def test_deliver_table_rejects_empty_file(
    db_session: Session, project: Project, admin_user: User
) -> None:
    tool, conversation = _tool(db_session, project, admin_user)
    path = _write_session_csv(conversation, "empty.csv", "")

    result = asyncio.run(
        tool.execute({"action": "deliver_table", "path": path, "display_name": "Empty"})
    )

    assert "error" in result


def test_deliver_table_keeps_file_visible_but_rejects_invisible_branch_conversation(
    db_session: Session, project: Project, admin_user: User
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"delivery-{uuid.uuid4().hex[:8]}",
    )
    db_session.add(branch)
    db_session.flush()
    with selected_branch_scope(branch.id):
        tool, conversation = _tool(db_session, project, admin_user)
        path = _write_session_csv(conversation, "branch.csv", "athlete_id,name\na1,Ada\n")
    db_session.commit()

    result = asyncio.run(
        tool.execute(
            {
                "action": "deliver_table",
                "path": path,
                "display_name": "Branch Athlete Baseline",
            }
        )
    )

    assert result["error"] == (
        "deliver_table cannot resolve its conversation in the selected project branch; "
        "no DataTable was created"
    )
    assert (
        db_session.exec(
            select(DataTable).where(col(DataTable.display_name) == "Branch Athlete Baseline")
        ).all()
        == []
    )

    with selected_branch_scope(branch.id):
        delivered = asyncio.run(
            tool.execute(
                {
                    "action": "deliver_table",
                    "path": path,
                    "display_name": "Branch Athlete Baseline",
                }
            )
        )
        table = db_session.get(DataTable, uuid.UUID(delivered["datatable_id"]))
        edge = db_session.exec(
            select(AssetEdge).where(
                col(AssetEdge.downstream_id) == table.id,
                col(AssetEdge.edge_type) == "generated_from",
            )
        ).one()

    assert table is not None
    assert table.project_branch_id == branch.id
    assert edge.project_branch_id == branch.id
