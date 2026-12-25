"""Pure target helpers shared by row and resume relationship materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import (
    _direct_target_identity,
    _EntityEndpointRef,
    _json_hash,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    relationship_target_columns,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.record_reference_window import (
    ReferencedIdentifierWindow,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    coerce_target_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.target_window import TargetWindow
from backend.modules.ontology.tabular_mapping.source_value_format import (
    fanned_source_values,
    is_fanned,
)


def relationship_source_value_sets(
    rel: dict[str, Any],
    *,
    row: Mapping[str, Any],
    row_index: int,
) -> list[tuple[Any, ...]]:
    """The identity value tuples one source row names for one relationship.

    A scalar mapping names exactly one, which may be empty; a json_array
    mapping names one per element and may name none. Returning a list in both
    cases keeps every caller on the same shape, so a fanned mapping cannot be
    half-handled by a path that only ever expected one tuple.
    """

    columns = rel["source_columns"]
    if not is_fanned(rel):
        return [tuple(row.get(column) for column in columns)]
    column = columns[0]
    return [
        (value,)
        for value in fanned_source_values(row.get(column), column=column, row_index=row_index)
    ]


def resolved_mapping_is_self_referential(
    resolved_rel: _ResolvedRelationshipMapping,
    *,
    mapping_id: uuid.UUID,
) -> bool:
    """Return whether a target row may appear later in the same source.

    Only the mapping's own entities are still being created while its rows
    stream; another mapping on the same table (venues derived from the games
    table) already has its entities and resolves as an ordinary direct
    target. Resume uses this same predicate to rebuild forward-reference
    intents from the committed prefix, so the live and recovered paths
    cannot diverge.
    """

    target_mapping = resolved_rel.target_mapping
    return target_mapping is not None and target_mapping.id == mapping_id


def mapped_target(resolved_rel: _ResolvedRelationshipMapping) -> TabularOntologyMapping:
    """The target mapping of a relationship resolved through one; never an identifier one."""

    if resolved_rel.target_mapping is None:
        raise RelationshipTargetResolutionError(
            "a relationship resolved by identifier has no target mapping"
        )
    return resolved_rel.target_mapping


def deferred_unresolved_reason(
    resolved_rel: _ResolvedRelationshipMapping, target_identity: dict[str, Any]
) -> Callable[[], str | None]:
    """Why a target stays unresolved, computed only if a report sample asks for it.

    An identifier window knows the reason (no holder, several holders, not
    readable); a mapping target carries none.
    """

    def reason() -> str | None:
        lookup = resolved_rel.direct_target_entities_by_identity
        if not isinstance(lookup, TargetWindow):
            return None
        return lookup.unresolved_reason(tuple(target_identity.values()))

    return reason


def unresolved_report(
    resolved_rel: _ResolvedRelationshipMapping, target_identity: dict[str, Any]
) -> dict[str, Any]:
    """How the row path reports one unresolved target: ``UnresolvedTargetTally.record`` kwargs.

    A target of another project is reported by a value-free reason only. An
    entry whose cells name the run's own records is the exception for a cell
    whose record gave no value: that failure is about the run's own records,
    so the sample names the cell and says why.
    """

    foreign_reason = resolved_rel.foreign_unresolved_reason
    lookup = resolved_rel.direct_target_entities_by_identity
    if isinstance(lookup, ReferencedIdentifierWindow) and lookup.discloses_reason(
        tuple(target_identity.values())
    ):
        foreign_reason = None
    return {
        "foreign_reason": foreign_reason,
        "reason": deferred_unresolved_reason(resolved_rel, target_identity),
    }


def resolved_join_interval(
    resolved_rel: _ResolvedRelationshipMapping,
    *,
    row_index: int,
    target_identity: dict[str, Any],
) -> tuple[Any, Any] | None:
    if resolved_rel.join_targets is None:
        return None
    return resolved_rel.join_targets.interval(row_index, _json_hash(target_identity))


def row_relationship_targets(
    resolved_rel: _ResolvedRelationshipMapping,
    *,
    row: dict[str, Any],
    row_index: int,
) -> Iterable[tuple[dict[str, Any], Entity | _EntityEndpointRef | None]]:
    """Return target identities and resolved targets for one source row."""

    rel = resolved_rel.relationship
    if resolved_rel.join_targets is not None:
        # The join form resolves by row index, never by source value, and
        # validation forbids fanning it, so it is untouched here.
        return resolved_rel.join_targets.resolutions(row_index)
    direct_targets = resolved_rel.direct_target_entities_by_identity
    target_columns = relationship_target_columns(rel)
    value_sets = relationship_source_value_sets(rel, row=row, row_index=row_index)
    if not value_sets:
        # A fanned column naming nothing is the same statement as a NULL
        # scalar: no edge, and no unresolved-target report either, because
        # the source did not claim a target that went missing.
        return []
    resolutions: list[tuple[dict[str, Any], Entity | _EntityEndpointRef | None]] = []
    for values in value_sets:
        target_identity = coerce_target_identity(
            dict(zip(target_columns, values)), resolved_rel.target_identity_types
        )
        if target_identity is None:
            resolutions.append((_direct_target_identity(rel, row, values), None))
            continue
        target_values = tuple(target_identity.values())
        if any(value in (None, "") for value in target_values):
            resolutions.append((target_identity, None))
            continue
        target: Entity | _EntityEndpointRef | None
        if direct_targets is not None:
            target = direct_targets.get(target_values)
        else:
            target = resolved_rel.target_entities_by_row_key.get(
                _row_key(mapped_target(resolved_rel).datatable_id, target_identity)
            )
        resolutions.append((target_identity, target))
    return resolutions


def row_links_required_target(
    required: Iterable[_ResolvedRelationshipMapping], *, row: dict[str, Any], row_index: int
) -> bool:
    """Whether any ``row_requires_target`` entry links this row to a live target."""

    return any(
        target is not None
        for resolved_rel in required
        for _identity, target in row_relationship_targets(
            resolved_rel, row=row, row_index=row_index
        )
    )


def row_target_batches(
    resolved_rel: _ResolvedRelationshipMapping, *, row: dict[str, Any], row_index: int
) -> Iterable[list[tuple[dict[str, Any], Any, tuple[Any, Any] | None]]]:
    """The row's targets in batches of (identity, target, join interval).

    A join streams its matches in batches; any other mapping has one batch.
    """

    if resolved_rel.join_targets is not None:
        return resolved_rel.join_targets.record_batches(row_index)
    targets = row_relationship_targets(resolved_rel, row=row, row_index=row_index)
    return [[(target_identity, target, None) for target_identity, target in targets]]


def self_reference_target_row_keys(
    rows: Iterable[dict[str, Any]],
    *,
    mapping_id: uuid.UUID,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> set[str]:
    """Return all same-run direct targets one source window may resolve."""

    keys: set[str] = set()
    for row_index, row in enumerate(rows):
        for resolved in resolved_relationship_mappings:
            if not resolved_mapping_is_self_referential(resolved, mapping_id=mapping_id):
                continue
            rel = resolved.relationship
            try:
                value_sets = relationship_source_value_sets(rel, row=row, row_index=row_index)
            except RowDataError:
                # This runs in the batch prefetch, outside the per-row failure
                # handling, so raising here would end the run over one bad
                # cell. Resolution raises on the same row moments later, where
                # it is counted and reported with its real index.
                continue
            for values in value_sets:
                identity = coerce_target_identity(
                    dict(zip(rel["target_identity_columns"], values)),
                    resolved.target_identity_types,
                )
                if identity is None:
                    continue
                if any(value in (None, "") for value in identity.values()):
                    continue
                keys.add(_row_key(mapped_target(resolved).datatable_id, identity))
    return keys


__all__ = [
    "mapped_target",
    "relationship_source_value_sets",
    "resolved_join_interval",
    "resolved_mapping_is_self_referential",
    "row_relationship_targets",
    "row_target_batches",
    "self_reference_target_row_keys",
    "deferred_unresolved_reason",
    "unresolved_report",
]
