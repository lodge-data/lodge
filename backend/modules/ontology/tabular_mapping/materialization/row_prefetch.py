"""Windowed lookup keys for row-per-entity materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from types import MappingProxyType
from typing import Any

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    stable_relationship_contribution_key,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    MappingValidationError,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    relationship_contribution_cache,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContribution,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    RelationshipKey,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    mapped_target,
    relationship_source_value_sets,
    resolved_mapping_is_self_referential,
    row_relationship_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.target_window import TargetWindow
from backend.modules.ontology.tabular_mapping.materialization.unresolved_targets import (
    unresolved_target_row_key,
)


@dataclass(frozen=True)
class PriorRow:
    row_index: int
    row: dict[str, Any]
    row_key: str
    entity_id: uuid.UUID | None


@dataclass(frozen=True)
class RelationshipWindowKeys:
    relationships: set[RelationshipKey]
    contributions: set[str]


def prefetch_direct_target_windows(
    rows: list[dict[str, Any]],
    *,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> list[TargetWindow]:
    """Resolve every large direct and identifier target once for the current write batch."""

    # The plan is keyed by the source shape as well as the columns: a fanned
    # mapping reads the same column as a list of keys, so two relationships
    # over one column in different formats ask for different identities.
    plans: dict[tuple[int, tuple[str, ...], str], tuple[TargetWindow, dict[str, Any]]] = {}
    for resolved in resolved_relationship_mappings:
        cache = resolved.direct_target_entities_by_identity
        if not isinstance(cache, TargetWindow):
            continue
        rel = resolved.relationship
        plans.setdefault(
            (id(cache), tuple(rel["source_columns"]), str(rel.get("source_value_format") or "")),
            (cache, rel),
        )
    identities_by_cache: dict[int, tuple[TargetWindow, set[tuple[Any, ...]]]] = {}
    for cache, rel in plans.values():
        _window, identities = identities_by_cache.setdefault(id(cache), (cache, set()))
        for row_index, row in enumerate(rows):
            try:
                value_sets = relationship_source_value_sets(rel, row=row, row_index=row_index)
            except RowDataError:
                # Prefetch is a warm-up, not the place a row fails. Resolution
                # raises on the same row moments later, where the failure is
                # counted against the run and reported with its index; raising
                # here would turn one bad cell into a dead materialization.
                continue
            for values in value_sets:
                if any(value in (None, "") for value in values):
                    continue
                normalized = cache.normalized_identity(values)
                if normalized is not None:
                    identities.add(normalized)
    prefetched: list[TargetWindow] = []
    try:
        for cache, identities in identities_by_cache.values():
            cache.prefetch(identities)
            prefetched.append(cache)
    except BaseException:
        release_direct_target_windows(prefetched)
        raise
    return prefetched


def release_direct_target_windows(caches: Iterable[TargetWindow]) -> None:
    for cache in caches:
        cache.release_window()


@contextmanager
def direct_target_window_scope(
    rows: list[dict[str, Any]],
    *,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> Iterator[None]:
    """Prefetch strict direct targets and release them on every exit path."""

    caches = prefetch_direct_target_windows(
        rows,
        resolved_relationship_mappings=resolved_relationship_mappings,
    )
    try:
        yield
    finally:
        release_direct_target_windows(caches)


@contextmanager
def relationship_contribution_window_scope(
    cache: dict[str, uuid.UUID],
    contribution_keys: Iterable[str],
) -> Iterator[None]:
    """Prefetch contribution IDs once and release them on every exit path."""

    if not isinstance(cache, relationship_contribution_cache.RelationshipContributionIdCache):
        yield
        return
    cache.prefetch(contribution_keys)
    try:
        yield
    finally:
        cache.release_window()


def prior_rows_for_window(
    rows: list[dict[str, Any]],
    *,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
    existing: dict[str, ExistingContribution],
    start_index: int = 0,
    resolved_entity_ids: Mapping[str, uuid.UUID] = MappingProxyType({}),
) -> list[PriorRow]:
    """The window's rows whose record already exists, with that record's id.

    A row reaches an existing record through this mapping's earlier
    contribution, or through an identifier a record from another table holds
    (``resolved_entity_ids``, by row key).
    """

    if not existing and not resolved_entity_ids:
        return []
    prior_rows: list[PriorRow] = []
    for row_index, row in enumerate(rows, start=start_index):
        row_key = _window_row_key(row, datatable_id=datatable_id, validation=validation)
        if row_key is None:
            continue
        prior = existing.get(row_key)
        if prior is not None:
            entity_id = prior.entity_id
        elif row_key in resolved_entity_ids:
            entity_id = resolved_entity_ids[row_key]
        else:
            continue
        prior_rows.append(
            PriorRow(row_index=row_index, row=row, row_key=row_key, entity_id=entity_id)
        )
    return prior_rows


def existing_entity_ids(prior_rows: Iterable[PriorRow]) -> set[uuid.UUID]:
    return {item.entity_id for item in prior_rows if item.entity_id is not None}


def unresolved_target_entity_ids(
    rows: Iterable[dict[str, Any]],
    *,
    datatable_id: uuid.UUID,
    existing: dict[str, ExistingContribution],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> set[uuid.UUID]:
    """Return fallback endpoint ids needed to derive this window's keys."""

    entity_ids: set[uuid.UUID] = set()
    for row in rows:
        for resolved in resolved_relationship_mappings:
            fallback_key = unresolved_target_row_key(
                row=row,
                datatable_id=datatable_id,
                relationship=resolved.relationship,
            )
            prior = existing.get(fallback_key) if fallback_key is not None else None
            if prior is not None and prior.entity_id is not None:
                entity_ids.add(prior.entity_id)
    return entity_ids


def unresolved_target_row_keys(
    rows: Iterable[dict[str, Any]],
    *,
    datatable_id: uuid.UUID,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> set[str]:
    return {
        key
        for row in rows
        for resolved in resolved_relationship_mappings
        if (
            key := unresolved_target_row_key(
                row=row,
                datatable_id=datatable_id,
                relationship=resolved.relationship,
            )
        )
        is not None
    }


def existing_relationship_keys(
    prior_rows: Iterable[PriorRow],
    *,
    existing_entities_by_id: dict[uuid.UUID, Entity],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> set[RelationshipKey]:
    """Return prior direct-edge keys needed by one source-row window."""

    return relationship_window_keys(
        prior_rows,
        mapping_id=None,
        existing_entities_by_id=existing_entities_by_id,
        resolved_relationship_mappings=resolved_relationship_mappings,
    ).relationships


def relationship_window_keys(
    prior_rows: Iterable[PriorRow],
    *,
    mapping_id: uuid.UUID | None,
    existing_entities_by_id: dict[uuid.UUID, Entity],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    datatable_id: uuid.UUID | None = None,
    existing: dict[str, ExistingContribution] | None = None,
    result: Any = None,
) -> RelationshipWindowKeys:
    """Return edge and contribution keys needed by one source window.

    With ``result`` supplied, self-referential targets the direct resolvers
    miss are derived the way the row loop will resolve them, so their keys are
    prefetched instead of failing the strict contribution cache.
    """

    relationship_keys: set[RelationshipKey] = set()
    contribution_keys: set[str] = set()
    if not resolved_relationship_mappings:
        return RelationshipWindowKeys(relationship_keys, contribution_keys)
    for item in prior_rows:
        row = item.row
        if item.entity_id is None:
            continue
        source_entity = existing_entities_by_id.get(item.entity_id)
        from_entity_id = item.entity_id if source_entity is None else source_entity.id
        for resolved in resolved_relationship_mappings:
            rel = resolved.relationship
            if resolved.join_targets is not None:
                # Join fanout is streamed and prefetched in bounded match
                # windows during edge materialization. Reading it here would
                # decode every match twice and retain a whole source batch's
                # fanout in Python sets.
                continue
            is_self_reference = mapping_id is not None and resolved_mapping_is_self_referential(
                resolved, mapping_id=mapping_id
            )
            for target_identity, target in row_relationship_targets(
                resolved,
                row=row,
                row_index=item.row_index,
            ):
                target_id = target.id if target is not None else None
                if target_id is None and datatable_id is not None and existing is not None:
                    fallback_key = unresolved_target_row_key(
                        row=row,
                        datatable_id=datatable_id,
                        relationship=rel,
                    )
                    fallback = existing.get(fallback_key) if fallback_key is not None else None
                    if fallback is not None and fallback.entity_id is not None:
                        fallback_target = existing_entities_by_id.get(fallback.entity_id)
                        target_id = fallback_target.id if fallback_target is not None else None
                if target_id is None and is_self_reference and result is not None:
                    target_id = self_target_entity_id(
                        resolved, target_identity, result=result, existing=existing
                    )
                if target_id is None:
                    continue
                relationship_type = str(rel["relationship_type"])
                relationship_keys.add((from_entity_id, target_id, relationship_type))
                if mapping_id is not None:
                    contribution_keys.add(
                        stable_relationship_contribution_key(
                            projector_key=TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
                            source_scope={
                                "mapping_id": str(mapping_id),
                                "row_key": item.row_key,
                                "source_columns": list(rel["source_columns"]),
                            },
                            relationship_type=relationship_type,
                            from_entity_id=from_entity_id,
                            to_entity_id=target_id,
                        )
                    )
    return RelationshipWindowKeys(relationship_keys, contribution_keys)


def self_target_entity_id(
    resolved: _ResolvedRelationshipMapping,
    target_identity: dict[str, Any],
    *,
    result: Any,
    existing: dict[str, ExistingContribution] | None,
) -> uuid.UUID | None:
    """The endpoint a self-referential target resolves to in the row loop.

    The row loop resolves these targets from the run's own entities. A target
    row that already materialized in this run answers directly; one later in
    the current window will reuse its prior contribution's entity. A target
    the run creates fresh is declared new when its edge is written, so an
    unmatched id here only costs one extra key in the prefetch query.
    """

    if any(value in (None, "") for value in target_identity.values()):
        return None
    target_key = _row_key(mapped_target(resolved).datatable_id, target_identity)
    ref = result.entity_ref(target_key)
    if ref is not None:
        return ref.entity.id
    prior = existing.get(target_key) if existing is not None else None
    return prior.entity_id if prior is not None else None


def _window_row_key(
    row: dict[str, Any],
    *,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
) -> str | None:
    try:
        identities = _identity_values(
            row,
            validation.identity_columns,
            allow_blank_values=validation.allow_blank_identity_values,
        )
    except MappingValidationError:
        return None
    return _row_key(datatable_id, identities)


def prefetch_row_window(
    batch: list[dict[str, Any]],
    *,
    start_index: int,
    mapping_id: uuid.UUID,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
    existing: Any,
    existing_entities_by_id: Any,
    relationship_cache: Any,
    relationship_contribution_ids: Any,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    resolved_entity_ids: Mapping[str, uuid.UUID],
    result: Any,
) -> None:
    """Load the prior entities, edges and contribution ids one row window reads."""

    prior_rows = prior_rows_for_window(
        batch,
        datatable_id=datatable_id,
        validation=validation,
        existing=existing,
        start_index=start_index,
        resolved_entity_ids=resolved_entity_ids,
    )
    existing_entities_by_id.prefetch(
        existing_entity_ids(prior_rows)
        | set(resolved_entity_ids.values())
        | unresolved_target_entity_ids(
            batch,
            datatable_id=datatable_id,
            existing=existing,
            resolved_relationship_mappings=resolved_relationship_mappings,
        )
    )
    window_keys = relationship_window_keys(
        prior_rows,
        mapping_id=mapping_id,
        existing_entities_by_id=existing_entities_by_id,
        resolved_relationship_mappings=resolved_relationship_mappings,
        datatable_id=datatable_id,
        existing=existing,
        result=result,
    )
    relationship_cache.prefetch(window_keys.relationships)
    result.prefetch_stamped_edges(window_keys.relationships)
    if isinstance(
        relationship_contribution_ids,
        relationship_contribution_cache.RelationshipContributionIdCache,
    ):
        relationship_contribution_ids.prefetch(window_keys.contributions)


__all__ = [
    "RelationshipWindowKeys",
    "existing_entity_ids",
    "existing_relationship_keys",
    "direct_target_window_scope",
    "prefetch_direct_target_windows",
    "prefetch_row_window",
    "prior_rows_for_window",
    "release_direct_target_windows",
    "relationship_contribution_window_scope",
    "relationship_window_keys",
    "self_target_entity_id",
    "unresolved_target_entity_ids",
    "unresolved_target_row_keys",
]


def direct_target_batches(
    rows: Iterator[dict[str, Any]],
    *,
    batch_size: Callable[[], int],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> Iterator[list[dict[str, Any]]]:
    """Yield source windows; ``batch_size`` is asked afresh as each window opens."""
    while batch := list(islice(rows, batch_size())):
        with direct_target_window_scope(
            batch,
            resolved_relationship_mappings=resolved_relationship_mappings,
        ):
            yield batch
