"""Admission of project assets to agent tools.

An agent tool reads on the person's governed session. Row-level security hides
an asset the person cannot read, and the asset's ``agent`` operation
requirements decide whether the agent may use a visible one. An unreadable
asset and an agent-denied asset are refused with the same detail.

The workspace tools that use this module return whole assets, so a denial on
any field of an asset refuses the asset as well.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, TypeVar

from sqlalchemy import Select, and_, exists, func, select
from sqlalchemy.dialects.postgresql import array
from sqlmodel import Session

from backend.core.agent.project_capabilities import AgentProjectAccessError
from backend.core.auth.base import AuthUser
from backend.core.auth.database_principal import database_principal
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
    visible_ids,
)

_Row = TypeVar("_Row")


@contextmanager
def agent_asset_read_scope(
    session: Session, project_id: uuid.UUID, user: AuthUser | None, detail: str
) -> Iterator[None]:
    """Stamp the project's tenant and the person on the agent's session."""
    if user is None:
        raise AgentProjectAccessError("authenticated user context is required")
    project = session.get(Project, project_id)
    if project is None or resolve_project_authz(session, project_id, user) is None:
        raise AgentProjectAccessError(detail)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(database_principal(user)),
    ):
        from backend.core.agent.pipeline_read_evidence import begin_reader

        begin_reader(session, project_id)
        yield


def agent_asset_operation_visible(project_id: uuid.UUID, kind: AssetKind, asset_id: Any) -> Any:
    """Filter denied agent operations before paging, without disclosing their IDs."""
    checks = []
    for operation in required_operations("agent"):
        denied = func.lodge_denied_access_operations(
            project_id, kind.value, array([asset_id]), operation
        ).table_valued("target_id", "property_name")
        checks.append(~exists(select(1).select_from(denied)))
    return and_(*checks)


def _admitted_ids(
    session: Session, project_id: uuid.UUID, asset_kind: AssetKind, ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    """Visible ids with no agent denial on the asset or any of its fields."""
    visible = visible_ids(session, project_id, asset_kind, ids)
    denied = operation_denials(session, project_id, asset_kind, visible, "agent")
    return visible - set(denied)


def require_agent_asset(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser | None,
    detail: str,
) -> None:
    """Refuse an asset the person cannot read or the agent may not use."""
    with agent_asset_read_scope(session, project_id, user, detail):
        if asset_id not in _admitted_ids(session, project_id, asset_kind, [asset_id]):
            raise AgentProjectAccessError(detail)
        _record_asset_reads(session, project_id, asset_kind, [asset_id])


def admitted_agent_assets(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    rows: Sequence[_Row],
    user: AuthUser | None,
    record_reads: bool = True,
) -> list[_Row]:
    """The listed assets the agent may use, in their original order.

    One statement checks visibility and one checks agent requirements for the
    whole listing. ``record_reads=False`` is for a listing that only decides
    which assets a later statement may name; that statement records the inputs
    it actually reads.
    """
    ids = [row.id for row in rows]  # type: ignore[attr-defined]
    with agent_asset_read_scope(session, project_id, user, "Project not found"):
        admitted = _admitted_ids(session, project_id, asset_kind, ids)
        if record_reads:
            _record_asset_reads(session, project_id, asset_kind, admitted)
    return [row for row in rows if row.id in admitted]  # type: ignore[attr-defined]


def _record_asset_reads(session, project, kind, identifiers):
    from backend.core.agent.pipeline_read_evidence import active, record_sources
    from backend.modules.assets import model_for

    if not active():
        return
    for identity in identifiers:
        row = session.get(model_for(kind), identity)
        if row is None or session.is_modified(row, include_collections=True):
            raise AgentProjectAccessError("The asset changed before its access evidence was saved")
        # Existing callers may have loaded an ORM object before taking the
        # fence. Emit only the refreshed value whose requirements are captured.
        session.refresh(row)
    record_sources(
        session,
        project,
        [{"asset_kind": kind.value, "asset_id": str(identity)} for identity in identifiers],
    )


@dataclass(frozen=True)
class AgentAssetPage:
    rows: list[Any]
    #: Offset into the unfiltered listing just after the last returned row.
    next_offset: int
    has_more: bool


def admitted_agent_page(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    statement: Select,
    user: AuthUser | None,
    limit: int,
    offset: int = 0,
) -> AgentAssetPage:
    """One page of an ordered asset listing, counting only admitted rows.

    Refused rows never shorten a page: further rows are read until ``limit``
    admitted rows are found and one more admitted row decides ``has_more``.
    Offsets index the unfiltered listing, so a page continues where the last
    one stopped.
    """
    page: list[Any] = []
    cursor = next_offset = offset
    while True:
        batch = session.scalars(statement.offset(cursor).limit(limit + 1)).all()
        admitted = {
            row.id
            for row in admitted_agent_assets(
                session, project_id=project_id, asset_kind=asset_kind, rows=batch, user=user
            )
        }
        for index, row in enumerate(batch):
            if row.id not in admitted:
                continue
            if len(page) == limit:
                return AgentAssetPage(page, next_offset, True)
            page.append(row)
            next_offset = cursor + index + 1
        if len(batch) <= limit:
            return AgentAssetPage(page, next_offset, False)
        cursor += len(batch)


def admitted_agent_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    statement: Select,
    user: AuthUser | None,
    limit: int | None = None,
) -> list[Any]:
    """Run an asset listing and keep the first ``limit`` rows the agent may use."""
    if limit is None:
        return admitted_agent_assets(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            rows=session.scalars(statement).all(),
            user=user,
        )
    return admitted_agent_page(
        session,
        project_id=project_id,
        asset_kind=asset_kind,
        statement=statement,
        user=user,
        limit=limit,
    ).rows


__all__ = [
    "AgentAssetPage",
    "admitted_agent_assets",
    "admitted_agent_page",
    "admitted_agent_rows",
    "agent_asset_operation_visible",
    "agent_asset_read_scope",
    "require_agent_asset",
]
