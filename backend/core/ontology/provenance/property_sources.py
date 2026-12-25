"""Which source assets supplied each of an entity's property values.

The profile's per-property summaries count evidence by source kind
("datatable") but never name the source, so a reader cannot tell which table
or tab a value came from without opening its full evidence list. This read
names the distinct sources per property in one pass: physical provenance rows
plus row-mode tabular contributions, which record their evidence lazily and
so never appear as physical rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of_label
from backend.core.ontology.provenance.read import TARGET_ENTITY_PROPERTY
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.assets import AssetKind

ACTIVE_STATUS = "active"
# Distinct (property, source) pairs read per query. An entity's sources are a
# handful of tables and documents; the bound only guards a pathological hub,
# and the response says when it was reached instead of looking complete.
MAX_SOURCE_PAIRS = 2000


def entity_property_sources(
    session: Session,
    *,
    entity_ids: Sequence[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Return ``{"properties": {name: [source, ...]}, "complete": bool}``.

    Each source is ``{"kind", "id", "name"}``; ``name`` is ``None`` when the
    asset kind has no display name or the asset no longer exists.
    """

    physical = _physical_pairs(
        session,
        entity_ids=entity_ids,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
    )
    tabular = _tabular_pairs(
        session,
        entity_ids=entity_ids,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
    )
    complete = len(physical) <= MAX_SOURCE_PAIRS and len(tabular) <= MAX_SOURCE_PAIRS
    pairs = list(dict.fromkeys([*physical[:MAX_SOURCE_PAIRS], *tabular[:MAX_SOURCE_PAIRS]]))
    names = _source_names(session, [(kind, source_id) for _, kind, source_id in pairs])
    properties: dict[str, list[dict[str, Any]]] = {}
    for property_name, kind, source_id in pairs:
        properties.setdefault(property_name, []).append(
            {
                "kind": kind,
                "id": str(source_id),
                "name": names.get((kind, source_id)),
            }
        )
    for sources in properties.values():
        sources.sort(
            key=lambda source: (source["name"] is None, source["name"] or "", source["id"])
        )
    return {"properties": properties, "complete": complete}


def _physical_pairs(
    session: Session,
    *,
    entity_ids: Sequence[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> list[tuple[str, str, uuid.UUID]]:
    table = "ontology_property_provenance"
    rows = session.execute(
        select(
            OntologyPropertyProvenance.property_name,
            OntologyPropertyProvenance.source_kind,
            OntologyPropertyProvenance.source_id,
        )
        .where(
            col(OntologyPropertyProvenance.entity_id).in_(list(entity_ids)),
            col(OntologyPropertyProvenance.tenant_id).is_not_distinct_from(tenant_id),
            col(OntologyPropertyProvenance.project_id) == project_id,
            owned_by_clause(
                OntologyPropertyProvenance,
                owner_of_label(project_branch_id, table=table, session=session),
            ),
            col(OntologyPropertyProvenance.target_kind) == TARGET_ENTITY_PROPERTY,
            col(OntologyPropertyProvenance.status) == ACTIVE_STATUS,
        )
        .distinct()
        .limit(MAX_SOURCE_PAIRS + 1)
        .execution_options(include_all_project_branches=True)
    ).all()
    return [(str(name), str(kind), source_id) for name, kind, source_id in rows]


def _tabular_pairs(
    session: Session,
    *,
    entity_ids: Sequence[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> list[tuple[str, str, uuid.UUID]]:
    table = "entity_tabular_contributions"
    contribution = EntityTabularContribution
    written = contribution.output_locator["properties"]  # type: ignore[index]
    # A mapping writes the same property list on every row it contributes,
    # so collapse to one list per table before unnesting: a hub entity's
    # thousands of source rows become a handful.
    per_table = (
        select(contribution.datatable_id, written.label("properties"))
        .join(
            TabularOntologyMapping,
            col(TabularOntologyMapping.id) == col(contribution.mapping_id),
        )
        .where(
            col(contribution.entity_id).in_(list(entity_ids)),
            col(contribution.tenant_id).is_not_distinct_from(tenant_id),
            col(contribution.project_id) == project_id,
            owned_by_clause(
                contribution,
                owner_of_label(project_branch_id, table=table, session=session),
            ),
            col(contribution.relationship_id).is_(None),
            col(contribution.error).is_(None),
            col(TabularOntologyMapping.status) == ACTIVE_STATUS,
            func.jsonb_typeof(written) == "array",
        )
        .distinct()
        .subquery()
    )
    rows = session.execute(
        select(
            func.jsonb_array_elements_text(per_table.c.properties).label("property_name"),
            per_table.c.datatable_id,
        )
        .distinct()
        .limit(MAX_SOURCE_PAIRS + 1)
    ).all()
    return [
        (str(name), AssetKind.DATATABLE.value, datatable_id)
        for name, datatable_id in rows
        if datatable_id is not None
    ]


def _source_names(
    session: Session, refs: Sequence[tuple[str, uuid.UUID]]
) -> dict[tuple[str, uuid.UUID], str]:
    # Imported here: the lineage name loader lives in the API layer and pulls
    # the asset registry, which this read module must not load at import time.
    from backend.modules.lineage.asset_names import load_asset_names

    known: list[tuple[AssetKind, uuid.UUID]] = []
    for kind, source_id in dict.fromkeys(refs):
        try:
            known.append((AssetKind(kind), source_id))
        except ValueError:
            continue
    return {
        (kind.value, source_id): name
        for (kind, source_id), name in load_asset_names(session, known).items()
    }


__all__ = ["MAX_SOURCE_PAIRS", "entity_property_sources"]
