"""Complete, paged entity search for ontology explorers and custom apps.

Every statement runs on the caller's governed session, so row-level security
on ``entities`` and ``entity_search_terms`` (and the candidate function
``lodge_entity_search_candidate_ids``) leaves out every entity the caller
cannot read before ranking: a hidden entity is absent from the results, from
``total``, and from every page boundary.

A public read also withholds entities whose ``embed`` requirement the viewer
does not meet. Those are found among the query's matches in one batched check
and subtracted inside the ranking CTE that the total and the page are both
taken from, so the same three properties hold for them.
"""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    current_project_branch_id,
)
from backend.core.security.sql_safety import escape_ilike
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.identity_resolution.type_scope import (
    world_view_excluded_entity_types,
)
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.permissions.data_access.public_embed import public_embed_hidden
from backend.modules.permissions.disclosure import is_public_disclosure

router = APIRouter()


@router.get("/search")
async def search_entities(
    project_id: uuid.UUID = Query(...),
    q: str = Query(..., min_length=1, max_length=200),
    entity_type: list[str] = Query(default=[]),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    include_all: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Search every visible entity by indexed name and alias.

    ``limit`` and ``offset`` bound transport, not ontology access. Clients can
    continue through ``next_offset`` until ``has_more`` is false.
    """

    def _compute() -> dict:
        with get_session() as session:
            verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            tenant_id = project_tenant_id(session, project_id)
            excluded_entity_types = (
                []
                if include_all
                else sorted(
                    world_view_excluded_entity_types(
                        session,
                        tenant_id=tenant_id,
                        project_id=project_id,
                    )
                )
            )
            needle = q.strip().lower()
            safe_needle = escape_ilike(needle)
            search_params = {
                "project_id": project_id,
                "tenant_id": tenant_id,
                "needle": needle,
                "contains": f"%{safe_needle}%",
                "prefix": f"{safe_needle}%",
                "word_prefix": f"% {safe_needle}%",
                "limit": limit,
                "offset": offset,
                "excluded_entity_types": excluded_entity_types,
                "entity_types": sorted(set(entity_type)),
                "current_project_branch_id": current_project_branch_id(),
            }
            withheld_ids: list[uuid.UUID] = []
            if is_public_disclosure():
                matched = session.execute(_matching_ids_sql(), search_params).scalars().all()
                withheld_ids = sorted(
                    public_embed_hidden(session, project_id, AssetKind.ENTITY, matched)
                )
            result_rows = session.execute(
                _entity_search_sql(),
                {**search_params, "withheld_ids": withheld_ids},
            ).all()
            result_ids = [row.id for row in result_rows if row.id is not None]
            total = int(result_rows[0].total_matches) if result_rows else 0
            entities = (
                session.exec(select(Entity).where(col(Entity.id).in_(result_ids))).all()
                if result_ids
                else []
            )
            by_id = {entity.id: entity for entity in entities}
            rows = [
                {
                    "id": str(entity.id),
                    "canonical_name": entity.canonical_name,
                    "entity_type": entity.entity_type,
                    "mention_count": entity.mention_count or 0,
                }
                for entity in (by_id.get(entity_id) for entity_id in result_ids)
                if entity is not None
            ]
            return {
                "results": rows,
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(rows) < total,
                "next_offset": offset + len(rows) if offset + len(rows) < total else None,
            }

    return await asyncio.to_thread(_compute)


def _match_predicates() -> str:
    """The WHERE shared by the ranking query and the public embed probe.

    One definition, because the probe only subtracts the right rows if it matches
    exactly the population the ranking query is about to rank.
    """
    test_scope_predicate = branch_resource_overlay_predicate_sql(
        "entity_row", resource_kind="entity"
    )
    return f"""
              search.project_id = :project_id
              AND search.entity_id IN (
                  SELECT lodge_entity_search_candidate_ids(:project_id, :contains)
              )
              AND search.archived_at IS NULL
              AND lower(search.search_text) ILIKE :contains ESCAPE '\\'
              AND NOT (entity_row.entity_type = ANY(CAST(:excluded_entity_types AS text[])))
              AND (
                cardinality(CAST(:entity_types AS text[])) = 0
                OR entity_row.entity_type = ANY(CAST(:entity_types AS text[]))
              )
              AND {test_scope_predicate}
    """


def _matching_ids_sql():
    """Every entity the query matches, for the public embed check."""
    return text(
        f"""
        SELECT DISTINCT search.entity_id AS id
        FROM entity_search_terms search
        JOIN entities entity_row ON entity_row.id = search.entity_id
        WHERE {_match_predicates()}
        """
    ).bindparams(bindparam("project_id", type_=PG_UUID(as_uuid=True)))


def _entity_search_sql():
    return text(
        f"""
        -- Order: an exact name first; then by how much of the term IS the
        -- query (trigram similarity), so "Strait of Hormuz" outranks a
        -- headline that merely begins with "Hormuz"; then the match kind
        -- (prefix before word-prefix before contains) breaks ties.
        WITH ranked AS (
            SELECT
                search.entity_id AS id,
                min(
                    CASE
                      WHEN lower(search.search_text) = :needle THEN 0
                      WHEN lower(search.search_text) LIKE :prefix ESCAPE '\\' THEN 1
                      WHEN lower(search.search_text) LIKE :word_prefix ESCAPE '\\' THEN 2
                      ELSE 3
                    END
                ) AS match_rank,
                max(similarity(lower(search.search_text), :needle)) AS similarity_rank,
                max(search.mention_count) AS mention_rank,
                min(search.search_text) AS display_rank
            FROM entity_search_terms search
            JOIN entities entity_row ON entity_row.id = search.entity_id
            WHERE {_match_predicates()}
              -- Subtracted here, inside the CTE the total and the page are both
              -- taken from, so a withheld entity is absent from the results,
              -- absent from the count, and does not occupy a page slot.
              AND NOT (search.entity_id = ANY(CAST(:withheld_ids AS uuid[])))
            GROUP BY search.entity_id
        ), page AS (
            SELECT ranked.*
            FROM ranked
            ORDER BY
                (ranked.match_rank = 0) DESC,
                ranked.similarity_rank DESC,
                ranked.match_rank ASC,
                ranked.mention_rank DESC,
                ranked.display_rank ASC,
                ranked.id ASC
            OFFSET :offset
            LIMIT :limit
        ), totals AS (
            SELECT count(*) AS total_matches FROM ranked
        )
        SELECT page.id, totals.total_matches
        FROM totals
        LEFT JOIN page ON true
        ORDER BY
            (page.match_rank = 0) DESC,
            page.similarity_rank DESC,
            page.match_rank ASC,
            page.mention_rank DESC,
            page.display_rank ASC,
            page.id ASC
        """
    ).bindparams(bindparam("project_id", type_=PG_UUID(as_uuid=True)))


__all__ = ["router"]
