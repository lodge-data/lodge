"""run_python ``deliver_table``: persist a session CSV as a governed DataTable.

A computed result (a graph aggregation staged to CSV, a transformed frame)
is otherwise trapped inside the run_python session — read-only, ephemeral.
This action registers it as a first-class project DataTable, which is the
bridge a governed flow needs: the DataTable can then be mapped into an
operational object type via tabular ontology ingest so the computed values
land as governed operational facts, not a throwaway export.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent._source_refs import source_ref
from backend.core.agent.artifact_materialization_tool import _optional_text
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import (
    emitter_from_invocation,
    provenance_marker,
    record_asset_ref_citations,
)
from backend.core.agent.run_python.bounded_file import (
    SessionFileReadError,
    SessionFileTooLarge,
    read_bounded_file,
)
from backend.core.agent.run_python.session_executor import (
    MAX_DELIVER_BYTES,
    resolve_session_file,
    session_workdir,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    require_branch_owned_table,
)
from backend.core.tables.ingestion.core import create_table_from_dataframe, parse_file
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import record_edge


def deliver_session_table(
    *,
    session_factory,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    auth_user: AuthUser | None,
    tool_input: dict[str, Any],
    context: AgentInvocationContext | None = None,
) -> dict[str, Any]:
    relative = str(tool_input.get("path") or "")
    if not relative:
        return {"error": "deliver_table requires path to a session CSV or Excel file"}
    display_name = _optional_text(tool_input.get("display_name"), limit=512)
    if not display_name:
        return {"error": "deliver_table requires display_name for the DataTable"}
    role = _optional_text(tool_input.get("role"), limit=128) or "agent_generated_table"

    workdir = session_workdir(conversation_id)
    source_path = resolve_session_file(workdir, relative)
    try:
        content = read_bounded_file(source_path, max_bytes=MAX_DELIVER_BYTES)
    except SessionFileTooLarge:
        limit_mb = MAX_DELIVER_BYTES // (1024 * 1024)
        return {"error": f"{relative!r} exceeds the {limit_mb}MB delivery limit"}
    except SessionFileReadError as exc:
        return {"error": str(exc)}
    if not content:
        return {"error": f"{relative!r} is empty; write the computed rows before delivering"}

    try:
        df = parse_file(content, source_path.name)
    except Exception as exc:  # noqa: BLE001 - surface parse failures to the agent
        return {"error": f"could not parse {relative!r} as a table: {exc}"}
    if df.empty:
        return {"error": f"{relative!r} produced no rows"}

    with session_factory() as session:
        project = verify_project_access(
            session, project_id, auth_user or user_id, capability="asset.read.content"
        )
        conversation = visible_scoped_row_or_none(session, Conversation, conversation_id)
        if conversation is None or conversation.project_id != project_id:
            return {
                "error": (
                    "deliver_table cannot resolve its conversation in the selected "
                    "project branch; no DataTable was created"
                ),
                "error_kind": "branch_scope_mismatch",
                "retryable": False,
            }
        # Re-delivering the same-named table refreshes it in place (same
        # datatable_id), so an ontology mapping re-materialized over it
        # updates its entities by identity instead of duplicating them.
        existing = session.exec(
            select(DataTable)
            .where(col(DataTable.project_id) == project_id)
            .where(col(DataTable.display_name) == display_name)
            .where(col(DataTable.archived_at).is_(None))
            .order_by(col(DataTable.created_at).desc())
        ).first()
        if existing is not None:
            # Re-delivering over a Main-owned table from inside a branch has to
            # refresh the branch's own copy. A DataTable carries a physical
            # relation, so it uses the ingestion-specific fork that
            # re-materializes one rather than the generic row copy, which would
            # clone pg_table_name and collide on the global unique key.
            existing = require_branch_owned_table(
                session,
                branch_for_table_write(session, project_id=project_id),
                existing,
                action="deliver a table over it",
            )
        table = create_table_from_dataframe(
            session,
            project_id,
            display_name,
            df,
            source_filename=source_path.name,
            target_datatable_id=existing.id if existing is not None else None,
            materialization_context={"source": "run_python.deliver_table"},
        )
        replaced = existing is not None
        row_count = int(table.row_count or len(df))
        columns = [str(column) for column in df.columns][:64]
        attached = session.exec(
            select(AgentProjectAsset)
            .where(AgentProjectAsset.tenant_id == project.tenant_id)
            .where(AgentProjectAsset.project_id == project_id)
            .where(AgentProjectAsset.conversation_id == conversation_id)
            .where(AgentProjectAsset.asset_kind == AssetKind.DATATABLE.value)
            .where(AgentProjectAsset.asset_id == table.id)
        ).first()
        attachment_metadata = {
            "source": "run_python.deliver_table",
            "role": role,
            "row_count": row_count,
            "columns": columns,
            "agent_generated": True,
        }
        if attached is None:
            attached = AgentProjectAsset(
                tenant_id=project.tenant_id,
                project_id=project_id,
                conversation_id=conversation_id,
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=table.id,
                display_name=table.display_name,
                summary=_optional_text(tool_input.get("summary"), limit=2048)
                or f"Generated table: {table.display_name}",
                metadata_json=attachment_metadata,
                created_by=user_id,
            )
        else:
            attached.display_name = table.display_name
            attached.summary = (
                _optional_text(tool_input.get("summary"), limit=2048)
                or attached.summary
                or f"Generated table: {table.display_name}"
            )
            attached.metadata_json = attachment_metadata
        session.add(attached)
        # Provenance is mandatory for asset writes: the agent loop rejects any
        # non-read mutation whose result carries no lineage (see loop/runner.py
        # provenance contract). A computed DataTable is generated by the agent's
        # conversation, so record that whole-table generated_from edge
        # automatically -- the same lineage deliver_file records for generated
        # files -- rather than forcing the caller to hand-cite an asset just to
        # persist a table. The edge spans whole assets, so no sub-cell locator.
        emitter = emitter_from_invocation(context, fallback_user_id=user_id)
        record_edge(
            session,
            upstream_kind=AssetKind.CONVERSATION,
            upstream_id=conversation_id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=table.id,
            edge_type="generated_from",
            tenant_id=project.tenant_id,
            created_by=user_id,
            emitter=emitter,
            edge_metadata={
                "display_surface": "agent_datatable",
                "display_name": table.display_name,
                "row_count": row_count,
            },
        )
        records = 1
        # When the agent cites the graph/tables it aggregated from, thread those
        # upstream sources into the DataTable's lineage so the computed facts
        # trace back to the governed data they were derived from.
        records += record_asset_ref_citations(
            session,
            raw_asset_refs=tool_input.get("source_refs"),
            default_edge_type="cites",
            target_kind=AssetKind.DATATABLE,
            target_id=table.id,
            target_locator=None,
            context=context,
            tenant_id=project.tenant_id,
            user_id=user_id,
            expected_project_id=project_id,
        )
        session.commit()
        result = {
            "render_hint": "datatable_materialized",
            "datatable_id": str(table.id),
            "display_name": table.display_name,
            "row_count": row_count,
            "columns": columns,
            "role": role,
            "replaced": replaced,
            "message": (
                f"{'Refreshed' if replaced else 'Persisted'} {row_count} rows as governed "
                f"DataTable {table.display_name!r} (id {table.id}). "
                + (
                    "This reused the existing same-named table, so re-materializing "
                    "the mapping over it updates its operational facts in place. "
                    if replaced
                    else "To land these as governed operational facts, map this DataTable "
                    "into an operational object type via tabular ontology ingest. "
                )
            ).strip(),
            "source_refs": [
                source_ref(
                    kind=AssetKind.DATATABLE,
                    asset_id=table.id,
                    locator=None,
                    label=table.display_name,
                    edge_type="generated_from",
                )
            ],
        }
        return provenance_marker(result, records=records)
