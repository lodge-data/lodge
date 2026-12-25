"""Bounded, branch-scoped overview of what a project holds.

An external agent connected over MCP starts by reading the project workspace;
the in-app agent had no equivalent and spent its first steps searching for
one. This tool answers "what is in this project" with aggregate counts and
short ranked lists only: no read here scales with the number of records, so
a project with hundreds of thousands of entities costs the same few indexed
aggregates as an empty one.

Every read goes through the caller's tenant and principal scope (row-level
security) and the ambient project branch, the same readers the project
workspace and the entity browser use.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from sqlalchemy.exc import SQLAlchemyError

from backend.core.agent.contracts import Tool

logger = logging.getLogger(__name__)

TOP_ENTITY_TYPES = 15
TOP_TABLES = 10
TOP_APPS = 10
TOP_CONNECTORS = 10
# Each section is one aggregate; a project whose aggregate cannot finish in
# this window reports that section as unavailable instead of stalling the turn.
SECTION_STATEMENT_TIMEOUT_MS = 8_000

_T = TypeVar("_T")


class ProjectOverviewUnavailable(RuntimeError):
    """The overview cannot be read for this caller in this context."""


def read_project_overview(session, project_id: uuid.UUID, caller) -> dict[str, Any]:
    """Return the bounded overview for ``project_id`` on the ambient branch."""

    from sqlmodel import col, select

    from backend.core.agent.asset_access import admitted_agent_assets
    from backend.core.agent.pipeline_read_evidence import current_evidence
    from backend.core.agent.project_sql_catalog import agent_usable_tables
    from backend.core.authz.resolver import resolve_project_authz
    from backend.core.connectors.service_state import in_service_clause
    from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
    from backend.models.connectors.configs import ConnectorConfig
    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.projects import Project
    from backend.models.tables.data_tables import DataTable
    from backend.models.workspaces.app import AppWorkspace
    from backend.modules.assets import AssetKind, gallery_visible_kinds, kind_facet_counts
    from backend.modules.ontology.read_model_entities import active_entity_counts_by_type
    from backend.modules.project_branches.main_references import bounded_statement

    if current_evidence() is not None:
        # A pipeline agent's reads become recorded inputs of its step. An
        # aggregate over every record cannot be recorded as bounded evidence,
        # so the overview refuses rather than read outside the evidence trail.
        raise ProjectOverviewUnavailable(
            "get_project_overview is not available inside a pipeline agent step; "
            "use get_corpus_profile, which records the inputs it counts."
        )
    project = session.get(Project, project_id)
    if project is None:
        raise ProjectOverviewUnavailable("Project not found.")
    unavailable: dict[str, str] = {}

    def section(name: str, read: Callable[[], _T]) -> _T | None:
        try:
            with bounded_statement(session, SECTION_STATEMENT_TIMEOUT_MS):
                return read()
        except SQLAlchemyError as exc:
            logger.warning(
                "project overview section %s failed for project %s",
                name,
                project_id,
                exc_info=True,
            )
            unavailable[name] = type(exc).__name__
            return None

    branch_id = current_project_branch_id()
    branch_name = "Main"
    if branch_id is not None:
        branch = session.get(ProjectBranch, branch_id)
        branch_name = branch.name if branch is not None else str(branch_id)

    authz = resolve_project_authz(session, project_id, caller) if caller is not None else None
    can_read_apps = authz is not None and "app.read" in authz.capabilities
    kinds = gallery_visible_kinds()
    labels = {info.kind: info.display_plural for info in kinds}
    # Entities are counted once, per type, below; the per-kind facet would
    # scan the same records again for their total. Every section runs on the
    # caller's governed connection and enforces agent operation admission so
    # partial-visibility callers see only assets their agent may read.
    kind_counts = section(
        "asset_counts",
        lambda: kind_facet_counts(
            session,
            project_id,
            kinds=[
                info.kind
                for info in kinds
                if info.kind != AssetKind.ENTITY
                and (can_read_apps or info.kind != AssetKind.APP_WORKSPACE)
            ],
            agent_only=True,
        ),
    )
    type_counts = section(
        "entity_types",
        lambda: active_entity_counts_by_type(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
            operation="agent",
        ),
    )

    def admitted_tables() -> list[DataTable]:
        rows = session.exec(
            select(DataTable).where(
                DataTable.project_id == project_id,
                DataTable.status == "active",
                col(DataTable.archived_at).is_(None),
                branch_scope_clause(DataTable),
            )
        ).all()
        return agent_usable_tables(session, project_id, caller, rows) if rows else []

    def admitted_apps() -> list[Any]:
        if not can_read_apps:
            return []
        rows = session.exec(
            select(
                AppWorkspace.id,
                AppWorkspace.name,
                AppWorkspace.description,
                AppWorkspace.updated_at,
            )
            .where(
                AppWorkspace.project_id == project_id,
                col(AppWorkspace.archived_at).is_(None),
                branch_scope_clause(AppWorkspace),
            )
            .order_by(col(AppWorkspace.updated_at).desc(), col(AppWorkspace.name))
        ).all()
        if not rows:
            return []
        return admitted_agent_assets(
            session,
            project_id=project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            rows=rows,
            user=caller,
            record_reads=False,
        )

    def admitted_connectors() -> list[Any]:
        # Connectors are access-controlled assets: list only the ones this
        # caller's agent may use, exactly as the tables section does.
        rows = session.exec(
            select(ConnectorConfig.id, ConnectorConfig.display_name, ConnectorConfig.connector_type)
            .where(ConnectorConfig.project_id == project_id, in_service_clause())
            .order_by(col(ConnectorConfig.created_at))
        ).all()
        if not rows:
            return []
        return admitted_agent_assets(
            session,
            project_id=project_id,
            asset_kind=AssetKind.CONNECTOR,
            rows=rows,
            user=caller,
            record_reads=False,
        )

    apps = section("apps", admitted_apps)
    tables = section("tables", admitted_tables)
    connectors = section("connectors", admitted_connectors)

    asset_counts = None
    if kind_counts is not None:
        counted = {labels.get(kind, kind.value): count for kind, count in kind_counts.items()}
        if type_counts is not None:
            counted[labels.get(AssetKind.ENTITY, AssetKind.ENTITY.value)] = sum(
                type_counts.values()
            )
        asset_counts = {
            label: count
            for label, count in sorted(counted.items(), key=lambda item: -item[1])
            if count
        }
    overview: dict[str, Any] = {
        "project": {
            "id": str(project.id),
            "name": project.name,
            "description": (project.description or "").strip(),
        },
        "branch": {"id": str(branch_id) if branch_id else None, "name": branch_name},
        "asset_counts": asset_counts,
        "apps": _listing(
            apps,
            TOP_APPS,
            lambda row: {
                "id": str(row.id),
                "name": row.name,
                **(
                    {"description": (row.description or "").strip()}
                    if (row.description or "").strip()
                    else {}
                ),
            },
        ),
        "entity_types": _listing(
            None
            if type_counts is None
            else sorted(type_counts.items(), key=lambda item: (-item[1], item[0])),
            TOP_ENTITY_TYPES,
            lambda item: {"name": item[0], "count": item[1]},
        ),
        "tables": _listing(
            None
            if tables is None
            else sorted(tables, key=lambda table: (-(table.row_count or 0), table.display_name)),
            TOP_TABLES,
            lambda table: {
                "id": str(table.id),
                "name": table.display_name,
                "rows": table.row_count or 0,
                "columns": len(table.columns or []),
            },
        ),
        "connectors": _listing(
            connectors,
            TOP_CONNECTORS,
            lambda row: {
                "name": row.display_name or row.connector_type,
                "type": row.connector_type,
            },
        ),
    }
    if unavailable:
        overview["unavailable_sections"] = unavailable
    return overview


def _listing(
    ranked: Sequence[_T] | None, limit: int, describe: Callable[[_T], dict[str, Any]]
) -> dict[str, Any] | None:
    """``total`` counts every item; ``items`` holds the first ``limit`` of them.

    ``None`` means the section could not be read, which differs from empty.
    """

    if ranked is None:
        return None
    return {"total": len(ranked), "items": [describe(item) for item in ranked[:limit]]}


class ProjectOverviewTool(Tool):
    """Typed, read-only project overview for the research agent."""

    def __init__(self, session_factory, project_id: uuid.UUID, *, auth_user) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "get_project_overview"

    def is_read_only(self) -> bool:
        return True

    def search_hint(self) -> str | None:
        return "project overview summary contents what is in this project counts entity types"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Overview of the current project on the current branch: record counts by "
                "asset kind, active apps, the largest entity types with counts, the largest "
                "data tables, and connected sources. Bounded regardless of project size. Call "
                "it first when you need to know what the project holds; it refreshes the "
                "project context shown at the start of the conversation."
            ),
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        }

    def history_token_budget(self) -> int | None:
        # The whole overview is one artifact the agent plans from; it is
        # bounded by construction, so shortening it would only drop sections.
        return 3_000

    async def execute(self, tool_input: dict) -> dict[str, Any]:
        return await asyncio.to_thread(self._read)

    def _read(self) -> dict[str, Any]:
        with self._session_factory() as session:
            try:
                return read_project_overview(session, self._project_id, self._auth_user)
            except ProjectOverviewUnavailable as exc:
                return {"error": str(exc)}


__all__ = ["ProjectOverviewTool", "read_project_overview"]
