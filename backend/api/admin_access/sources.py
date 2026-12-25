"""Name-based source choices respect the admitted viewer's content policies."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from backend.api.admin_access.common import require_access_observer, require_project
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.assets.registry import get_kind
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.input_approvals import (
    approvable_mapping_sql,
    mapping_revision_sql,
)
from backend.modules.permissions.data_access.record_source import live_filter

router = APIRouter()


@router.get("/projects/{project_id}/sources")
def source_choices(
    project_id: uuid.UUID,
    kind: AssetKind,
    q: str = Query(default="", max_length=200),
    offset: int = Query(default=0, ge=0),
    selected: list[uuid.UUID] = Query(default=[], max_length=100),
    branches: bool = False,
    user: AuthUser = Depends(require_access_observer),
) -> dict[str, Any]:
    """Name-matched sources of one kind; ``branches`` adds mappings on open branches.

    Only mappings may be chosen from a branch: an input approval of a branch
    mapping is scoped to that branch, and nothing else here is branch-scoped.
    """
    if kind == AssetKind.MODEL_STUDIO:
        raise HTTPException(status_code=400, detail="Choose a source inside the model workspace")
    if branches and kind != AssetKind.TABULAR_ONTOLOGY_MAPPING:
        raise HTTPException(status_code=400, detail="Only mappings can be chosen from a branch")
    module = get_kind(kind)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        scope, branch_name = live_filter(session, module.table_name), "NULL"
        if branches:
            scope = f" AND {approvable_mapping_sql('t')} AND t.status='active'"
            branch_name = "(SELECT b.name FROM project_branches b WHERE b.id=t.project_branch_id)"
        rows = (
            session.execute(
                text(
                    f"SELECT t.id,t.{module.name_column} AS name,{branch_name} AS branch_name,"
                    "count(*) OVER() AS total "
                    f"FROM {module.table_name} t "
                    f"WHERE t.project_id=:p{scope} "
                    f"AND t.{module.name_column} ILIKE :q "
                    "AND (NOT :selection OR t.id=ANY(:selected)) "
                    f"ORDER BY t.{module.name_column},t.id LIMIT 50 OFFSET :offset"
                ),
                {
                    "p": project_id,
                    "q": f"%{q}%",
                    "offset": offset,
                    "selection": bool(selected),
                    "selected": selected,
                },
            )
            .mappings()
            .all()
        )
        return {
            "sources": [
                {"id": row.id, "name": row.name, "branch_name": row.branch_name} for row in rows
            ],
            "total": rows[0].total if rows else 0,
            "offset": offset,
        }


@router.get("/projects/{project_id}/sources/{mapping_id}/revisions")
def mapping_input_revisions(
    project_id: uuid.UUID,
    mapping_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_access_observer),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        found = session.scalar(
            text(
                "SELECT m.datatable_id FROM tabular_ontology_mappings m WHERE "
                "m.id=:id AND m.project_id=:p AND "
                f"{approvable_mapping_sql('m')} AND "
                "m.status='active'"
            ),
            {"id": mapping_id, "p": project_id},
        )
        if found is None:
            raise HTTPException(status_code=404, detail="Mapping not found")
        # Main's revisions of the table, and the mapping's own branch's revisions.
        rows = (
            session.execute(
                text(
                    "SELECT a.id,a.emitted_at,count(*) OVER() AS total FROM "
                    "asset_materializations a JOIN tabular_ontology_mappings m ON m.id=:mapping "
                    "WHERE a.project_id=:p "
                    "AND a.asset_kind='datatable' AND a.asset_id=:table AND "
                    f"{mapping_revision_sql('m', 'a')} "
                    "AND a.metadata_json->>'transaction_id' IS NOT NULL ORDER BY "
                    "a.emitted_at DESC,a.id DESC LIMIT 50 OFFSET :offset"
                ),
                {"p": project_id, "table": found, "offset": offset, "mapping": mapping_id},
            )
            .mappings()
            .all()
        )
        return {
            "revisions": [{"id": row.id, "emitted_at": row.emitted_at} for row in rows],
            "total": rows[0].total if rows else 0,
        }
