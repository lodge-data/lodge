"""Check complete authenticated table inputs immediately before external delivery."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.models.access.users import User
from backend.models.pipelines import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.actor_access import actor_reader, run_actor
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError


def require_table_exports(
    session: Session, project: Project, run: ManagedPipelineRun, references: list[dict]
) -> None:
    identifiers = {
        uuid.UUID(ref["asset_id"]) for ref in references if ref.get("asset_kind") == "datatable"
    }
    if not identifiers:
        return
    actor = run_actor(session, project, run)
    # Delivery is a later transaction than queueing: every produced table and
    # its authenticated row manifest is now committed and visible to this reader.
    with actor_reader(session, project, actor) as reader:
        account = reader.get(User, actor)
        if account is None:
            raise ManagedPipelineValidationError("The pipeline's owner is unavailable")
        user = AuthUser(
            user_id=str(actor),
            email=account.email,
            display_name=account.display_name,
            tenant_id=account.tenant_id,
            is_admin=account.is_admin,
        )
        try:
            for identifier in sorted(identifiers):
                table = reader.get(DataTable, identifier)
                if (
                    table is None
                    or table.project_id != project.id
                    or table.tenant_id != project.tenant_id
                ):
                    raise PermissionError("Table input is unavailable")
                with open_governed_table_selection(
                    reader, table, user, operation="export", complete=True
                ) as selection:
                    for _batch in selection:
                        pass
        except PermissionError:
            raise ManagedPipelineValidationError(
                "The pipeline includes table content you cannot export"
            ) from None
