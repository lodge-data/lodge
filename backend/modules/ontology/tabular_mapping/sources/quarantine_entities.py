"""Archive the entities an unreadable mapping was the last source of."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import ARCHIVE_REASON_SOURCE_REMOVED
from backend.modules.ontology.identity_resolution.revisions.survivor_sources import (
    RemovedSource,
    unsupported_by_group,
)
from backend.modules.ontology.tabular_mapping.sources.quarantine_sql import tenant_sql

_PAGE = 5_000


def archive_unsupported_entities(session: Session, params: dict[str, Any]) -> int:
    """Archive this mapping's entities that nothing else supports; return how many.

    A merged record is supported by its members' sources too, and one that only
    this mapping still supported, through a member, goes with it.
    """

    removed = RemovedSource(
        mapping_ids=(params["mapping_id"],), datatable_ids=None, edits_keep=True
    )
    archived = 0
    after = uuid.UUID(int=0)
    while True:
        page = {**params, "after": after, "page_size": _PAGE}
        produced = list(session.scalars(text(_PRODUCED_SQL), page))
        if not produced:
            return archived
        after = produced[-1]
        retired = unsupported_by_group(
            session,
            project_id=params["project_id"],
            unsupported=session.scalars(
                text(_UNSUPPORTED_SQL), {**params, "produced_ids": produced}
            ),
            produced=produced,
            removed=removed,
        )
        if not retired:
            continue
        result = session.execute(
            text(
                "UPDATE entities e SET archived_at = :timestamp, updated_at = :timestamp, "
                "archived_reason = :reason "
                "WHERE e.id = ANY(CAST(:entity_ids AS uuid[])) AND e.project_id = :project_id "
                f"AND {tenant_sql('e')} AND e.archived_at IS NULL"
            ),
            {
                **params,
                "entity_ids": sorted(retired, key=str),
                "reason": ARCHIVE_REASON_SOURCE_REMOVED,
            },
        )
        archived += int(getattr(result, "rowcount", 0) or 0)


_PRODUCED_SQL = f"""
    SELECT DISTINCT c.entity_id
    FROM entity_tabular_contributions c
    WHERE c.project_id = :project_id
      AND {tenant_sql("c")}
      AND c.mapping_id = :mapping_id
      AND c.entity_id > :after
    ORDER BY c.entity_id
    LIMIT :page_size
"""

_UNSUPPORTED_SQL = f"""
    SELECT e.id
    FROM entities e
    WHERE e.project_id = :project_id
      AND {tenant_sql("e")}
      AND e.archived_at IS NULL
      AND e.id = ANY(CAST(:produced_ids AS uuid[]))
      AND NOT EXISTS (
        SELECT 1
        FROM entity_tabular_contributions other
        JOIN tabular_ontology_mappings other_mapping
          ON other_mapping.id = other.mapping_id
        WHERE other.entity_id = e.id
          AND other.project_id = :project_id
          AND {tenant_sql("other")}
          AND other.mapping_id != :mapping_id
          AND other_mapping.status = 'active'
      )
      AND NOT EXISTS (
        SELECT 1
        FROM entity_document_contributions doc
        WHERE doc.entity_id = e.id
          AND {tenant_sql("doc")}
      )
      AND NOT EXISTS (
        SELECT 1
        FROM ontology_entity_contributions contribution
        WHERE contribution.canonical_entity_id = e.id
          AND contribution.project_id = :project_id
          AND {tenant_sql("contribution")}
          AND contribution.status NOT IN ('stale', 'rejected', 'deleted')
      )
"""

__all__ = ["archive_unsupported_entities"]
