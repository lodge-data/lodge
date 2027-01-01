"""``load_records``: files and tables become linked records in one call."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from backend.core.agent import steering
from backend.core.agent.ontology_workspace.control_tool import OntologyWorkspaceControlTool
from backend.core.agent.ontology_workspace.shared import _ontology_definition_locator
from backend.core.agent.ontology_workspace.tabular_controls import (
    dispatch_table_mapping_materialization,
)
from backend.core.agent.ontology_workspace.tabular_run_payloads import _run_payload
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import provenance_marker
from backend.core.agent.record_setup.apply import PlanWriter, SavedPlan
from backend.core.agent.record_setup.plan import PlannedType, Problems, read_plan
from backend.core.agent.record_setup.schema import LOAD_RECORDS_SCHEMA
from backend.core.agent.record_setup.sources import TableFinder
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.asset_graph.assets.tabular_ontology import TABULAR_ONTOLOGY_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.ontology.projection.async_runs import (
    ACTIVE_STATUSES,
    enqueue_materialization_run,
)

# Loads this tool starts are normally seconds each. A longer one is handed to
# await_background_work, which can outlast the turn.
WAIT_SECONDS = 240
POLL_SECONDS = 0.5


class LoadRecordsTool(OntologyWorkspaceControlTool):
    """One call over the same types, mappings and loads the Data Map tool makes.

    Shares that tool's access checks and provenance; it adds no authority.
    """

    def name(self) -> str:
        return "load_records"

    def search_hint(self) -> str | None:
        return "load import csv spreadsheet file table into records ontology types links"

    def schema(self) -> dict:
        return {"name": self.name(), **LOAD_RECORDS_SCHEMA}

    def delegation_capabilities(self) -> frozenset[str]:
        return frozenset({"ontology.schema.write"})

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_definition"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        entries = [e for e in tool_input.get("record_types") or [] if isinstance(e, dict)]
        names = ", ".join(str(e.get("display_name") or e.get("name") or "") for e in entries)
        return ToolPreview(
            summary=f"load {names or 'records'} into the project",
            subject="ontology:records",
            details=[
                (str(e.get("display_name") or e.get("name")), f"from {e.get('from')}")
                for e in entries
            ],
        )

    async def execute(self, tool_input: dict) -> Any:
        try:
            started = await asyncio.to_thread(self._start, tool_input)
        except Exception as err:  # noqa: BLE001 - the agent reads the reason
            return {"error": str(getattr(err, "detail", None) or err)}
        if "error" in started:
            return started
        run_ids = [uuid.UUID(entry["run_id"]) for entry in started["loaded"]]
        give_up_at = time.monotonic() + WAIT_SECONDS
        while True:
            runs = await asyncio.to_thread(self._runs, run_ids)
            running = [str(run_id) for run_id, run in runs.items() if run["running"]]
            if not running or time.monotonic() >= give_up_at:
                break
            if self._conversation_id is not None and await asyncio.to_thread(
                steering.has_steering, self._conversation_id
            ):
                break
            await asyncio.sleep(POLL_SECONDS)
        return _report(started, runs, running)

    def _start(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Check and save the plan, then queue its loads."""
        problems = Problems()
        with self._session_factory() as session:
            project = self._require_admin_write(session)
            workspace = self._anchor_workspace(session, {})
            finder = TableFinder(
                self._session_factory,
                project=project,
                user_id=self._user_id,
                auth_user=self._auth_user,
                context=self._invocation_context,
            )
            plan = read_plan(
                tool_input.get("record_types"),
                find_table=lambda source: finder.resolve(session, source),
                problems=problems,
            )
            saved = PlanWriter(
                session,
                project=project,
                actor_id=self._user_id,
                reader=self._auth_user or self._user_id,
                problems=problems,
            ).save(plan)
            if problems.items:
                session.rollback()
                return {
                    "error": (
                        "Nothing was saved. Fix all of these and send the whole plan again: "
                        + " | ".join(problems.items)
                    ),
                    "problems": problems.items,
                }
            records = self._record(session, workspace, saved)
            loaded = [
                self._queue(session, project, item, mapping) for item, mapping in saved.mappings
            ]
            # Read while the rows are still attached: committing expires them.
            links = sorted(row.name for row in saved.created_links)
            session.commit()
        for entry in loaded:
            dispatch_table_mapping_materialization(entry)
        return provenance_marker(
            {
                "loaded": loaded,
                "links": links,
                **({"notes": saved.notes} if saved.notes else {}),
            },
            records=records,
        )

    def _record(self, session: Any, workspace: Any, saved: SavedPlan) -> int:
        records = 0
        for action, kind, rows in (
            ("create_entity_type", "entity_type", saved.created_types),
            ("update_entity_type", "entity_type", saved.updated_types),
            ("create_relationship_type", "relationship_type", saved.created_links),
        ):
            for row in rows:
                records += self._record_definition_generation(
                    session,
                    workspace,
                    action=action,
                    definition_kind=kind,
                    definition_id=row.id,
                    name=row.name,
                )
        for _item, mapping in saved.mappings:
            records += self._record_workspace_action(
                session,
                workspace,
                action="create_table_mapping"
                if mapping in saved.new_mappings
                else "materialize_table_mapping",
                target_locator=_ontology_definition_locator(
                    definition_kind="tabular_mapping",
                    definition_id=mapping.id,
                    name=mapping.name,
                ),
            )
        return records

    def _queue(self, session: Any, project: Any, item: PlannedType, mapping: Any) -> dict[str, Any]:
        # Queued together: admission holds each load until the ones it links to
        # have finished, so nothing here has to wait between them.
        add_partition_key(session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
        run = enqueue_materialization_run(
            session,
            mapping=mapping,
            datatable=item.table,
            tenant_id=project.tenant_id,
            actor_id=self._user_id,
        )
        session.flush()
        return {
            "type": item.name,
            "display_name": item.display_name,
            "table": item.table.display_name,
            "datatable_id": str(item.table.id),
            "mapping_id": str(mapping.id),
            "run_id": str(run.id),
            "status": run.status,
            "rows": int(item.table.row_count or 0),
            "properties": [entry["name"] for entry in item.fields],
        }

    def _runs(self, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        found: dict[uuid.UUID, dict[str, Any]] = {}
        with self._session_factory() as session:
            for run_id in run_ids:
                run = session.get(TabularOntologyMaterializationRun, run_id, populate_existing=True)
                if run is None:
                    raise ValueError(f"load {run_id} is no longer there")
                found[run_id] = {**_run_payload(run), "running": run.status in ACTIVE_STATUSES}
        return found


def _report(
    started: dict[str, Any], runs: dict[uuid.UUID, dict[str, Any]], running: list[str]
) -> dict[str, Any]:
    failed = []
    for entry in started["loaded"]:
        run = runs[uuid.UUID(entry["run_id"])]
        entry["status"] = run["status"]
        entry["records"] = run["entity_count"]
        entry["links"] = run["relationship_count"]
        for key in ("failures", "error", "failed_row_count"):
            if run.get(key):
                entry[key] = run[key]
        if entry["status"] != "completed" and entry["run_id"] not in running:
            failed.append(entry["type"])
    if running:
        started["message"] = (
            f"{len(running)} load(s) are still going. Call await_background_work with work_ids "
            f"{running} before relying on those records."
        )
    elif failed:
        started["message"] = (
            f"These did not load fully: {', '.join(failed)}. Read their errors, fix the plan and "
            "call this again."
        )
    else:
        started["message"] = (
            "Every type is loaded and linked. records counts distinct records and links counts "
            "the connections each type made."
        )
    return started


__all__ = ["LoadRecordsTool"]
