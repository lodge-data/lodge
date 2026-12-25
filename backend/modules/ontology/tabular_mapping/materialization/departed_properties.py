"""Remove a mapping's facts from records it no longer contributes to."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_scope_sql_params,
    current_project_branch_id,
)
from backend.core.ontology.branch_scope_sql import branch_overlay_predicate_sql
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.entity_survivors import members_of
from backend.modules.ontology.property_values.service import sync_property_values_for_entity_ids
from backend.modules.ontology.tabular_mapping.common import mapped_property_names
from backend.modules.ontology.tabular_mapping.materialization.property_purge import (
    purge_unsupported_entity_properties,
)
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch

_CHUNK = 5_000
# What activation folded onto a survivor, by the kind of value it tracks.
_FOLDED_PREFIXES = ("property:", "series:")


def strip_departed_mapping_properties(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    entity_type: str,
    tenant_id: uuid.UUID | None,
    entity_ids: set[uuid.UUID],
    projection_run_id: uuid.UUID | None,
) -> None:
    """Remove ``mapping``'s facts from records it no longer contributes to.

    For records another source keeps alive after ``mapping``'s contributions
    to them were deleted: a row that attached to another mapping's record and
    left the table, or the survivors of a mapping purge. Keys a surviving
    contributor or the type declares stay, and so do keys the records merged
    into a survivor supply. The value index re-derives for every rewritten
    record here, because these records are outside the run's materialized set
    that the run's own finalization re-derives.
    """

    by_names: dict[frozenset[str], set[uuid.UUID]] = defaultdict(set)
    ids = sorted(entity_ids, key=str)
    for offset in range(0, len(ids), _CHUNK):
        chunk = ids[offset : offset + _CHUNK]
        logical = _logical_ids(session, mapping.project_id, chunk)
        members = members_of(session, project_id=mapping.project_id, canonical_ids=logical.values())
        supplied = _names_supplied_by_members(session, mapping.project_id, members)
        for entity_id in chunk:
            names = supplied.get(logical[entity_id], frozenset())
            if names is not None:
                by_names[names].add(entity_id)
    for names, group in by_names.items():
        stripped = purge_unsupported_entity_properties(
            session,
            mapping=mapping,
            entity_type=entity_type,
            own_property_names=set(names),
            tenant_id=tenant_id,
            entity_ids=group,
            projection_run_id=projection_run_id,
        )
        if stripped:
            sync_property_values_for_entity_ids(
                session,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                entity_ids=stripped,
            )


def _logical_ids(
    session: Session, project_id: uuid.UUID, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Each id with the id merges know it by: a branch's working copy has its own."""
    branch_id = current_project_branch_id()
    logical = {entity_id: entity_id for entity_id in entity_ids}
    if branch_id is not None:
        logical |= logical_resource_ids_for_branch(
            session,
            branch_id=branch_id,
            project_id=project_id,
            resource_kind="entity",
            resource_ids=set(entity_ids),
        )
    return logical


def _names_supplied_by_members(
    session: Session,
    project_id: uuid.UUID,
    members: dict[uuid.UUID, list[uuid.UUID]],
) -> dict[uuid.UUID, frozenset[str] | None]:
    """The property names each survivor's members supply.

    None when a document supplies some: a document declares no names, so its
    record is left alone, as the purge leaves any record a document supports.
    """

    if not members:
        return {}
    member_ids = [member for ids in members.values() for member in ids]
    params = {**branch_scope_sql_params(), "project_id": project_id, "member_ids": member_ids}
    documented = set(
        session.execute(
            text(
                "SELECT DISTINCT document.entity_id FROM entity_document_contributions document "
                "WHERE document.entity_id = ANY(CAST(:member_ids AS uuid[])) "
                "AND document.project_id = :project_id AND "
                + branch_overlay_predicate_sql("document", table="entity_document_contributions")
            ),
            params,
        ).scalars()
    )
    mappings: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for row in session.execute(
        text(
            "SELECT DISTINCT contribution.entity_id, contribution.mapping_id "
            "FROM entity_tabular_contributions contribution "
            "WHERE contribution.entity_id = ANY(CAST(:member_ids AS uuid[])) "
            "AND contribution.project_id = :project_id AND "
            + branch_overlay_predicate_sql("contribution", table="entity_tabular_contributions")
        ),
        params,
    ):
        mappings[row.entity_id].add(row.mapping_id)
    declared = _declared_names(session, {item for ids in mappings.values() for item in ids})
    folded = {
        row.id: row.fold_provenance or {}
        for row in session.execute(
            select(Entity.id, Entity.fold_provenance).where(col(Entity.id).in_(list(members)))
        )
    }
    supplied: dict[uuid.UUID, frozenset[str] | None] = {}
    for survivor, ids in members.items():
        if documented.intersection(ids):
            supplied[survivor] = None
            continue
        names = {
            key.removeprefix(prefix)
            for key in folded.get(survivor, {})
            for prefix in _FOLDED_PREFIXES
            if key.startswith(prefix)
        }
        for member in ids:
            for mapping_id in mappings.get(member, ()):
                names.update(declared.get(mapping_id, ()))
        supplied[survivor] = frozenset(names)
    return supplied


def _declared_names(
    session: Session, mapping_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    return {
        mapping_id: mapped_property_names(config)
        for mapping_id, config in session.execute(
            select(TabularOntologyMapping.id, TabularOntologyMapping.mapping_config).where(
                col(TabularOntologyMapping.id).in_(list(mapping_ids))
            )
        )
    }


__all__ = ["strip_departed_mapping_properties"]
