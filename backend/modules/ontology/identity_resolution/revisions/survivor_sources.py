"""Which merged records still have a source, counting the records folded into them.

A resolution merge keeps one entity (the survivor) and archives the rest (its
members), but every sheet row and document keeps its evidence on the entity it
first produced. A survivor's sources are therefore its own evidence plus its
members'. Cleanup that looked only at the survivor's own evidence archived a
person whose row left one sheet while several others still listed them, and
every link that resolves through the merge then found nothing.

One rule serves every cleanup: a survivor stays while any record in its group
has evidence other than the source being removed, and goes with the last one.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import branch_scope_sql_params
from backend.core.ontology.branch_scope_sql import (
    branch_overlay_predicate_sql,
    current_project_branch_id,
)
from backend.models.knowledge.entities import ARCHIVE_REASON_SOURCE_REMOVED
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_survivors import members_of, survivor_ids

_CHUNK = 5_000
_SOURCE_KINDS = [AssetKind.DATATABLE.value, AssetKind.DOCUMENT.value]


@dataclass(frozen=True)
class RemovedSource:
    """The source a cleanup is taking away. Any other evidence keeps a record.

    A cleanup that deletes its evidence first has nothing to name here.
    """

    mapping_ids: tuple[uuid.UUID, ...] = ()
    #: Tables whose evidence counts only from another mapping that is still
    #: active: a superseded version's rows on them are leaving too. None applies
    #: that to every table.
    datatable_ids: tuple[uuid.UUID, ...] | None = ()
    document_ids: tuple[uuid.UUID, ...] = ()
    #: Whole tables that are leaving, whichever mapping read them.
    removed_table_ids: tuple[uuid.UUID, ...] = ()
    #: Of these row keys of the mapping, the ones its source still holds.
    #: None when the whole mapping is leaving.
    present_row_keys: Callable[[Iterable[str]], set[str]] | None = None
    #: Whether a recorded edit keeps a record, as it does for a purge.
    edits_keep: bool = False


def _chunks(entity_ids: Iterable[uuid.UUID]) -> Iterable[list[uuid.UUID]]:
    ids = list(dict.fromkeys(entity_ids))
    for offset in range(0, len(ids), _CHUNK):
        yield ids[offset : offset + _CHUNK]


def _current_row_id(id_sql: str, resource_kind: str) -> str:
    """The row that stands for a logical id here: a branch's working copy, else itself."""
    if current_project_branch_id() is None:
        return id_sql
    return f"""coalesce((
        SELECT change.resource_id FROM project_branch_changes change
        WHERE change.branch_id = :current_project_branch_id
          AND change.resource_kind = '{resource_kind}'
          AND change.logical_resource_id = {id_sql}
    ), {id_sql})"""


# One row per (survivor, record of its group): the parallel arrays below.
_GROUP = """
    unnest(CAST(:survivor_ids AS uuid[]), CAST(:source_ids AS uuid[]))
        AS source_group(survivor_id, source_id)
"""


def _elsewhere_sql() -> str:
    documents = branch_overlay_predicate_sql("document", table="entity_document_contributions")
    rows = branch_overlay_predicate_sql("contribution", table="entity_tabular_contributions")
    recorded = branch_overlay_predicate_sql("recorded", table="ontology_entity_contributions")
    return f"""
        SELECT DISTINCT source_group.survivor_id
        FROM {_GROUP}
        WHERE EXISTS (
            SELECT 1
            FROM entity_document_contributions document
            WHERE document.entity_id = source_group.source_id
              AND document.project_id = :project_id
              AND document.document_id <> ALL(CAST(:document_ids AS uuid[]))
              AND {documents}
        ) OR EXISTS (
            SELECT 1
            FROM entity_tabular_contributions contribution
            WHERE contribution.entity_id = source_group.source_id
              AND contribution.project_id = :project_id
              AND contribution.mapping_id <> ALL(CAST(:mapping_ids AS uuid[]))
              AND contribution.datatable_id <> ALL(CAST(:removed_table_ids AS uuid[]))
              AND {rows}
              AND (
                  (
                      NOT :every_table
                      AND contribution.datatable_id <> ALL(CAST(:datatable_ids AS uuid[]))
                  )
                  OR EXISTS (
                      SELECT 1 FROM tabular_ontology_mappings other_mapping
                      WHERE other_mapping.id = {
        _current_row_id("contribution.mapping_id", "tabular_ontology_mapping")
    }
                        AND other_mapping.status = 'active'
                  )
              )
        ) OR EXISTS (
            SELECT 1
            FROM ontology_entity_contributions recorded
            WHERE recorded.canonical_entity_id = source_group.source_id
              AND recorded.project_id = :project_id
              AND recorded.status NOT IN ('stale', 'rejected', 'deleted')
              AND (:edits_keep OR recorded.source_asset_kind = ANY(CAST(:source_kinds AS text[])))
              AND recorded.source_asset_id <> ALL(
                  CAST(:document_ids AS uuid[]) || CAST(:removed_table_ids AS uuid[])
              )
              AND coalesce(recorded.projector_id, '') <> ALL(CAST(:projector_ids AS text[]))
              AND {recorded}
        )
    """


def _own_rows_sql() -> str:
    rows = branch_overlay_predicate_sql("contribution", table="entity_tabular_contributions")
    return f"""
        SELECT source_group.survivor_id, contribution.row_key
        FROM {_GROUP}
        JOIN entity_tabular_contributions contribution
          ON contribution.entity_id = source_group.source_id
        WHERE contribution.project_id = :project_id
          AND contribution.mapping_id = ANY(CAST(:mapping_ids AS uuid[]))
          AND contribution.relationship_id IS NULL
          AND {rows}
    """


def _supported(
    session: Session,
    *,
    project_id: uuid.UUID,
    groups: dict[uuid.UUID, list[uuid.UUID]],
    removed: RemovedSource,
) -> set[uuid.UUID]:
    """Survivors whose listed records have evidence other than ``removed``."""
    # Deferred import: the projectors import the resolution package.
    from backend.modules.ontology.tabular_mapping.projectors.entity import (
        tabular_entity_projector_id,
    )

    params: dict[str, Any] = {
        **branch_scope_sql_params(),
        "project_id": project_id,
        "mapping_ids": list(removed.mapping_ids),
        "projector_ids": [tabular_entity_projector_id(item) for item in removed.mapping_ids],
        "document_ids": list(removed.document_ids),
        "removed_table_ids": list(removed.removed_table_ids),
        "datatable_ids": list(removed.datatable_ids or ()),
        "every_table": removed.datatable_ids is None,
        "edits_keep": removed.edits_keep,
        "source_kinds": _SOURCE_KINDS,
    }

    def pairs(survivors: Iterable[uuid.UUID]) -> dict[str, list[uuid.UUID]]:
        listed = [(survivor, source) for survivor in survivors for source in groups[survivor]]
        return {
            "survivor_ids": [survivor for survivor, _ in listed],
            "source_ids": [source for _, source in listed],
        }

    kept = set(session.execute(text(_elsewhere_sql()), {**params, **pairs(groups)}).scalars())
    undecided = [survivor for survivor in groups if survivor not in kept]
    if undecided and removed.present_row_keys is not None:
        rows = session.execute(text(_own_rows_sql()), {**params, **pairs(undecided)}).all()
        present = removed.present_row_keys({row.row_key for row in rows}) if rows else set()
        kept.update(row.survivor_id for row in rows if row.row_key in present)
    return kept


def survivors_with_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID],
    removed: RemovedSource,
) -> set[uuid.UUID]:
    """Of ``entity_ids``, those a merged member keeps supported without ``removed``."""
    kept: set[uuid.UUID] = set()
    for chunk in _chunks(entity_ids):
        groups = members_of(session, project_id=project_id, canonical_ids=chunk)
        if groups:
            kept |= _supported(session, project_id=project_id, groups=groups, removed=removed)
    return kept


def _survivors_of(
    session: Session, *, project_id: uuid.UUID, member_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    survivors = survivor_ids(session, project_id=project_id, entity_ids=member_ids)
    return sorted(
        {survivor for member, survivor in survivors.items() if survivor != member}, key=str
    )


def survivors_left_without_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    member_ids: Iterable[uuid.UUID],
    removed: RemovedSource,
) -> list[uuid.UUID]:
    """Live survivors that ``removed`` was the last source of, through these members.

    A survivor outlives its own source while a member has one, so the last
    member's cleanup is what retires it. Only records a source made are
    considered: one a person created stays, and so does one whose own mapping
    keeps records after their row leaves.
    """

    statement = text(
        f"""
        SELECT requested.id, survivor.source_mapping_id
        FROM unnest(CAST(:entity_ids AS uuid[])) AS requested(id)
        JOIN entities survivor ON survivor.id = {_current_row_id("requested.id", "entity")}
        WHERE survivor.project_id = :project_id
          AND survivor.archived_at IS NULL
          AND survivor.source_asset_kind = ANY(CAST(:source_kinds AS text[]))
        """
    )
    left: set[uuid.UUID] = set()
    for chunk in _chunks(member_ids):
        survivors = _survivors_of(session, project_id=project_id, member_ids=chunk)
        if not survivors:
            continue
        found = {
            row.id: row.source_mapping_id
            for row in session.execute(
                statement,
                {
                    **branch_scope_sql_params(),
                    "project_id": project_id,
                    "entity_ids": survivors,
                    "source_kinds": _SOURCE_KINDS,
                },
            )
        }
        keeping = _mappings_that_keep_missing_rows(
            session, {mapping_id for mapping_id in found.values() if mapping_id is not None}
        )
        candidates = [
            entity_id for entity_id, mapping_id in found.items() if mapping_id not in keeping
        ]
        if not candidates:
            continue
        members = members_of(session, project_id=project_id, canonical_ids=candidates)
        groups = {survivor: [survivor, *members.get(survivor, [])] for survivor in candidates}
        left |= set(candidates) - _supported(
            session, project_id=project_id, groups=groups, removed=removed
        )
    return sorted(left, key=str)


def unsupported_by_group(
    session: Session,
    *,
    project_id: uuid.UUID,
    unsupported: Iterable[uuid.UUID],
    produced: Iterable[uuid.UUID],
    removed: RemovedSource,
) -> set[uuid.UUID]:
    """What a cleanup archives once whole groups are counted.

    ``unsupported`` are the records with no other evidence of their own, and
    ``produced`` every record the source supported, merged-away ones included.
    """

    alone = set(unsupported)
    kept = survivors_with_sources(session, project_id=project_id, entity_ids=alone, removed=removed)
    left = survivors_left_without_sources(
        session, project_id=project_id, member_ids=produced, removed=removed
    )
    return (alone - kept) | set(left)


def _mappings_that_keep_missing_rows(
    session: Session, mapping_ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    # Deferred import: the mapping validators import the resolution package.
    from backend.modules.ontology.tabular_mapping.validation.fields import (
        MISSING_SOURCE_ROW_POLICY_KEEP,
        normalize_missing_source_row_policy,
    )

    keeping: set[uuid.UUID] = set()
    for mapping_id in mapping_ids:
        mapping = session.get(TabularOntologyMapping, mapping_id)
        if (
            mapping is not None
            and normalize_missing_source_row_policy(mapping.mapping_config)
            == MISSING_SOURCE_ROW_POLICY_KEEP
        ):
            keeping.add(mapping_id)
    return keeping


def removed_survivors_of(
    session: Session, *, project_id: uuid.UUID, member_ids: Iterable[uuid.UUID]
) -> list[uuid.UUID]:
    """Survivors of these members that a cleanup archived when their source left.

    The cleanup states that on the row (``ARCHIVE_REASON_SOURCE_REMOVED``). A
    record archived for any other reason, or for none that was recorded, is not
    returned, so nothing a person removed is ever brought back by a sync.
    """

    statement = text(
        f"""
        SELECT requested.id
        FROM unnest(CAST(:entity_ids AS uuid[])) AS requested(id)
        JOIN entities survivor ON survivor.id = {_current_row_id("requested.id", "entity")}
        WHERE survivor.project_id = :project_id
          AND survivor.archived_at IS NOT NULL
          AND survivor.archived_reason = :source_removed
        """
    )
    found: set[uuid.UUID] = set()
    for chunk in _chunks(member_ids):
        survivors = _survivors_of(session, project_id=project_id, member_ids=chunk)
        if survivors:
            found.update(
                session.execute(
                    statement,
                    {
                        **branch_scope_sql_params(),
                        "project_id": project_id,
                        "entity_ids": survivors,
                        "source_removed": ARCHIVE_REASON_SOURCE_REMOVED,
                    },
                ).scalars()
            )
    return sorted(found, key=str)


__all__ = [
    "RemovedSource",
    "removed_survivors_of",
    "survivors_left_without_sources",
    "survivors_with_sources",
    "unsupported_by_group",
]
