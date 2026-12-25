"""Retain actual agent reader evidence for its persisted pipeline invocation."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import text

from backend.core.middleware.principal_context import get_access_principal

if TYPE_CHECKING:
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.models.projects.projects import Project

_ACTIVE: ContextVar[ReadEvidence | None] = ContextVar("pipeline_agent_read_evidence", default=None)


@dataclass
class ReadEvidence:
    project: Project
    node: ManagedPipelineRunNode
    actor: uuid.UUID
    call: str | None
    tool: str
    sources: dict[str, dict] = field(default_factory=dict)
    reads: set[str] = field(default_factory=set)
    exports: set[str] = field(default_factory=set)
    markings: set[str] = field(default_factory=set)

    def add(self, sources: list[dict], reads=(), exports=()) -> None:
        self.reads.update(str(value) for value in reads if value is not None)
        self.exports.update(str(value) for value in exports if value is not None)
        for source in sources:
            identity = {key: value for key, value in source.items() if key != "properties"}
            key = json.dumps(identity, sort_keys=True)
            names = source.get("properties")
            if key not in self.sources:
                self.sources[key] = {
                    **identity,
                    "properties": None if names is None else list(names),
                }
            elif names is None:
                self.sources[key]["properties"] = None
            else:
                previous = self.sources[key]["properties"]
                if previous is not None:
                    self.sources[key]["properties"] = sorted(set(previous) | set(names))

    def publish(self, session) -> None:
        from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot
        from backend.modules.managed_pipelines.runtime.snapshot_capture import input_snapshot

        if not self.sources and not self.reads and not self.exports and not self.markings:
            return
        # Serialize only publication. Actual readers take their own local fence,
        # so nested governed connections never wait on an outer content reader.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:p,1963))"),
            {"p": str(self.project.id)},
        )
        from backend.modules.managed_pipelines.runtime.snapshot_access import (
            _require_model_sources,
            _require_table_sources,
        )

        current_sources = list(self.sources.values())
        _require_model_sources(session, self.project.id, current_sources, "read")
        _require_table_sources(session, self.project.id, current_sources, "read")
        sources = [value for _, value in sorted(self.sources.items())]
        body = {
            "tool": self.tool,
            "call": self.call,
            "sources": sources,
            "reads": sorted(self.reads),
            "exports": sorted(self.exports),
            "markings": sorted(self.markings),
        }
        previous = input_snapshot(session, self.project, self.node, self.actor)
        if previous is None:
            raise PermissionError(
                "This pipeline agent has no saved input access evidence. Rerun it."
            )
        capture_snapshot(
            session,
            self.project,
            self.node,
            body,
            actor_id=self.actor,
            sources=sources,
            parents=[previous],
            purpose="input",
            table_read_tuples=sorted(self.reads),
            table_export_tuples=sorted(self.exports),
            table_read_markings=sorted(self.markings),
        )


@contextmanager
def pipeline_tool_read_scope(session_factory, project_id, context, tool):
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.models.projects.projects import Project

    if context is None or context.conversation_id is None:
        yield None
        return
    state = None
    with session_factory() as session:
        ids = session.scalars(
            text(
                "SELECT id FROM managed_pipeline_run_nodes WHERE project_id=:p "
                "AND node_type='agent_run' AND status='running' AND counts->>'conversation_id'=:c"
            ),
            {"p": project_id, "c": str(context.conversation_id)},
        ).all()
        if ids:
            principal = get_access_principal()
            if len(ids) != 1 or principal is None or principal.kind != "user":
                raise PermissionError(
                    "The pipeline agent's current person is unavailable or ambiguous"
                )
            project = session.get(Project, project_id)
            node = session.get(ManagedPipelineRunNode, ids[0])
            if project is None or node is None:
                raise PermissionError("The pipeline agent's producing step is unavailable")
            from backend.modules.managed_pipelines.runtime.snapshot_access import require_node_state

            require_node_state(session, node)
            state = ReadEvidence(
                project,
                node,
                uuid.UUID(principal.principal_id),
                context.tool_call_id,
                tool if isinstance(tool, str) else tool.name(),
            )
    if state is None:
        yield None
        return
    token = _ACTIVE.set(state)
    try:
        yield state
    finally:
        _ACTIVE.reset(token)


def begin_reader(session, project_id) -> None:
    state = _ACTIVE.get()
    if state is None:
        return
    if state.project.id != project_id:
        raise PermissionError("The pipeline agent read belongs to another project")
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:p,1963))"), {"p": str(project_id)}
    )


def active() -> bool:
    return _ACTIVE.get() is not None


def current_evidence() -> ReadEvidence | None:
    return _ACTIVE.get()


@contextmanager
def restored_read_evidence(evidence: ReadEvidence | None):
    """Collect the same pipeline evidence in an isolated local reader."""
    token = _ACTIVE.set(evidence)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def require_conversation_reads(session, project_id, conversation_id):
    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.modules.managed_pipelines.runtime.snapshot_access import require_node_state

    ids = session.scalars(
        text(
            "SELECT id FROM managed_pipeline_run_nodes WHERE project_id=:p "
            "AND node_type='agent_run' AND status='running' AND counts->>'conversation_id'=:c"
        ),
        {"p": project_id, "c": str(conversation_id)},
    ).all()
    if len(ids) > 1:
        raise PermissionError("The pipeline agent's producing step is ambiguous")
    if ids:
        node = session.get(ManagedPipelineRunNode, ids[0])
        if node is None:
            raise PermissionError("The pipeline agent's producing step is unavailable")
        require_node_state(session, node)


def record_sources(session, project_id, sources: list[dict]) -> None:
    state = _ACTIVE.get()
    if state is None or not sources:
        return
    if state.project.id != project_id:
        raise PermissionError("The pipeline agent read belongs to another project")
    evidence = session.scalar(
        text("SELECT lodge_pipeline_snapshot_source_evidence(:p,CAST(:sources AS jsonb))"),
        {"p": project_id, "sources": json.dumps(sources)},
    )
    state.add(sources, evidence["read_tuples"], evidence["export_tuples"])


def record_table_reference(session, table, transaction, names, markings=()):
    state = _ACTIVE.get()
    if state is None:
        return
    source = {
        "asset_kind": "datatable",
        "asset_id": str(table.id),
        "properties": list(names),
        "table_scope": {
            "transaction": str(transaction) if transaction else None,
            "columns": list(names),
        },
    }
    record_sources(session, table.project_id, [source])
    state.markings.update(markings)


def record_table_batch(session, table, batch) -> None:
    state = _ACTIVE.get()
    if state is None:
        return
    sources = [
        {
            "asset_kind": "datatable",
            "asset_id": str(table.id),
            "properties": list(batch.selector["columns"]),
            "table_scope": {
                "transaction": batch.selector["transaction_id"],
                "columns": list(batch.selector["columns"]),
            },
        }
    ]
    record_sources(session, table.project_id, sources)
    state.add(sources, batch.tuple_ids, batch.operation_tuple_ids.get("export", ()))
    state.markings.update(batch.selector.get("schema_markings", ()))


def publish_pending(session) -> None:
    state = _ACTIVE.get()
    if state is not None:
        state.publish(session)


def record_model_read(session, subject, kind: str, evidence: dict) -> None:
    state = _ACTIVE.get()
    if state is None:
        return
    source = {
        "asset_kind": "model",
        "asset_id": str(subject.model_id),
        "model_subject": {"kind": kind, "id": str(subject.id)},
    }
    record_sources(session, subject.project_id, [source])
    state.add([source], evidence["read_tuples"], evidence["export_tuples"])


def protect_active_table_write(session, table):
    """The canonical row writer, never a discovered reference, asserts this write."""
    state = _ACTIVE.get()
    if state is None:
        return
    principal = get_access_principal()
    if (
        state.project.id != table.project_id
        or principal is None
        or (principal.kind, principal.principal_id) != ("user", str(state.actor))
    ):
        raise PermissionError("The table write requires its current pipeline person")
    from backend.modules.managed_pipelines.runtime.artifact_access import (
        protect_conversation_artifact,
    )

    conversation = state.node.counts.get("conversation_id")
    if not conversation:
        raise PermissionError("The table's producing pipeline conversation is unavailable")
    session.flush()
    protect_conversation_artifact(
        session, state.project, uuid.UUID(conversation), "datatable", table.id, written=True
    )
