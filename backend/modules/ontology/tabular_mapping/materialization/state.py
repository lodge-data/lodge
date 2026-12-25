"""Window-scoped state for tabular ontology row materialization."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_relationship_ledger_mode,
)
from backend.modules.ontology.tabular_mapping.common import _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.materialization.entity_windows import (
    in_memory_entity_id_windows,
    mark_in_memory_changed_entities,
    mark_in_memory_property_purged,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    PendingEntityPropertyProvenance,
    PendingRelationshipPropertyProvenance,
    PendingTabularEntityLineage,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    PendingTabularRelationship,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_ASSERTION_ID,
    KIND_CONTRIBUTION_ID,
    KIND_ENTITY_KEY,
    KIND_RELATIONSHIP_ID,
    KIND_RELATIONSHIP_KEY,
    KIND_STAMPED_EDGE,
    KIND_UNMATERIALIZED_ROW,
    KIND_UNRESOLVED_TARGET,
    RunEntityRef,
    RunScratch,
    stamped_edge_key,
)
from backend.modules.ontology.tabular_mapping.materialization.unresolved_targets_tally import (
    UnresolvedTargetTally,
)

# Failures persist on the run row, so the sample is capped while the count
# stays exact. Both materialization engines report through it.
MAX_FAILURE_SAMPLE = 100


class PriorOutputs(Protocol):
    """A completed run's outputs, as a relationship refresh reads them."""

    def entity_refs(self, row_keys: set[str]) -> dict[str, RunEntityRef]:
        """The parent run's entity for each row key it materialized."""
        ...

    def prefetch_relationship_evidence(self, contribution_keys: set[str]) -> None:
        """Load which of one window's relationship keys already have evidence."""
        ...

    def relationship_present(
        self,
        *,
        edge: Any,
        relationship_key: str,
        assertion_id: uuid.UUID,
        contribution_ids: Mapping[str, uuid.UUID],
    ) -> bool:
        """Whether this row's edge and its evidence already exist."""
        ...


@dataclass
class MaterializedRows:
    relationship_ledger_mode: Literal["legacy", "dual", "compact", "bundled"] = field(
        default_factory=tabular_relationship_ledger_mode
    )
    #: Destination for cross-batch facts at each drain.
    scratch: RunScratch | None = None
    # Resume mode widens intervals when a prior replace stamp cannot be recovered.
    #: Row keys seen since the last flush.
    seen_entity_keys: set[str] = field(default_factory=set)
    #: Scratch entity rows for the window, in row-loop order.
    pending_run_entities: list[dict[str, Any]] = field(default_factory=list)
    #: Row key -> run entity, including prefetched self-referential targets.
    entity_refs: dict[str, RunEntityRef] = field(default_factory=dict)
    missing_entity_ref_keys: set[str] = field(default_factory=set)
    #: A relationship refresh resolves rows to the parent run's entities and
    #: leaves outputs it finds already present untouched (``relationship_refresh``).
    prior_outputs: PriorOutputs | None = None
    #: Self-referential edges replayed after every run entity exists.
    pending_deferred_self_relationships: list[dict[str, Any]] = field(default_factory=list)
    seen_relationship_keys: set[str] = field(default_factory=set)
    seen_tabular_relationship_assertion_ids: set[uuid.UUID] = field(default_factory=set)
    #: Edge id -> created by this run.
    seen_relationship_ids: dict[uuid.UUID, bool] = field(default_factory=dict)
    #: (key, assertion id) pairs counted as new for the run inside this
    #: window; the flush takes back the count for any a prior window had.
    new_relationship_pairs: list[tuple[str, uuid.UUID]] = field(default_factory=list)
    # Edge keys stamped by this run; repeats widen the stored interval.
    stamped_edge_keys: set[str] = field(default_factory=set)
    prefetched_stamped_edge_keys: set[str] = field(default_factory=set)
    unstamped_edge_keys: set[str] = field(default_factory=set)
    unmaterialized_row_keys: set[str] = field(default_factory=set)
    prefetched_unmaterialized_row_keys: set[str] = field(default_factory=set)
    entity_ordinal: int = 0
    deferred_ordinal: int = 0
    pending_relationship_ids: set[uuid.UUID] = field(default_factory=set)
    materialized_entities: list[tuple[uuid.UUID, dict[str, Any]]] = field(default_factory=list)
    pending_entity_property_provenance: list[PendingEntityPropertyProvenance] = field(
        default_factory=list
    )
    pending_relationship_contribution_updates: list[dict[str, Any]] = field(default_factory=list)
    relationship_contribution_update_index: dict[uuid.UUID, int] = field(default_factory=dict)
    pending_relationship_property_provenance: list[PendingRelationshipPropertyProvenance] = field(
        default_factory=list
    )
    pending_entity_lineage: list[PendingTabularEntityLineage] = field(default_factory=list)
    verify_unchanged_outputs: bool = False
    pending_new_entities: list[Entity] = field(default_factory=list)
    pending_new_entity_values: list[dict[str, Any]] = field(default_factory=list)
    pending_existing_entity_update_values: list[dict[str, Any]] = field(default_factory=list)
    pending_new_relationships: list[EntityRelationship] = field(default_factory=list)
    pending_new_relationship_values: list[dict[str, Any]] = field(default_factory=list)
    #: Buffered edges remain cached after drain so later repeats widen them.
    pending_new_relationship_edges: list[PendingTabularRelationship] = field(default_factory=list)
    pending_relationship_contributions: list[OntologyRelationshipContribution] = field(
        default_factory=list
    )
    pending_relationship_contribution_values: list[dict[str, Any]] = field(default_factory=list)
    pending_tabular_relationship_assertion_values: list[dict[str, Any]] = field(
        default_factory=list
    )
    pending_tabular_relationship_bundle_values: list[dict[str, Any]] = field(default_factory=list)
    relationship_bundles_by_row_key: dict[tuple[uuid.UUID, str], dict[str, Any]] = field(
        default_factory=dict
    )
    #: Bundle observation index; repeats widen instead of appending.
    relationship_bundle_observation_index: dict[tuple[uuid.UUID, str, uuid.UUID], int] = field(
        default_factory=dict
    )
    #: Per-batch merged intervals for mappings relating every source row.
    relationship_observation_intervals: dict[
        tuple[uuid.UUID, str, uuid.UUID], tuple[datetime | None, datetime | None]
    ] = field(default_factory=dict)
    pending_tabular_contributions: list[EntityTabularContribution] = field(default_factory=list)
    pending_tabular_contribution_values: list[dict[str, Any]] = field(default_factory=list)
    observed_identifier_claim_ids: set[uuid.UUID] = field(default_factory=set)
    pending_identifier_claim_values: list[dict[str, Any]] = field(default_factory=list)
    pending_reused_identifier_claim_values: list[dict[str, Any]] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    row_count: int = 0
    entity_count: int = 0
    relationship_count: int = 0
    identifier_claim_count: int = 0
    failure_count: int = 0
    unresolved_targets: UnresolvedTargetTally = field(default_factory=UnresolvedTargetTally)

    # entities
    def record_row_failure(self, row_index: int, error: str) -> bool:
        """Count one row this run could not use, and sample it for the report.

        Every failure is counted; only the first MAX_FAILURE_SAMPLE are kept,
        because `failures` persists on the run row. Returns whether this call
        was the one that filled the sample, so a caller that wants to say so
        can log it once.
        """

        self.failure_count += 1
        if len(self.failures) < MAX_FAILURE_SAMPLE:
            self.failures.append({"row_index": row_index, "error": error})
            return len(self.failures) == MAX_FAILURE_SAMPLE
        return False

    def unresolved_target_count(self) -> int:
        return self.unresolved_targets.total(
            flushed_row_references=(
                self.scratch.count_keys(KIND_UNRESOLVED_TARGET) if self.scratch else None
            )
        )

    def record_materialized_entity(
        self,
        *,
        row_key: str,
        entity: Entity | _EntityEndpointRef,
        identities: dict[str, Any],
        identity_filter: dict[str, Any],
        contribution_id: uuid.UUID,
        is_new: bool,
        compiled_existing: bool = False,
        changed: bool = False,
    ) -> None:
        self.materialized_entities.append((entity.id, identities))
        self.pending_run_entities.append(
            {
                "ordinal": self.entity_ordinal,
                "row_key": row_key,
                "entity_id": entity.id,
                "contribution_id": contribution_id,
                "identity_filter_key": _identity_filter_key(identity_filter),
                "identity_filter": identity_filter,
                "is_new": is_new,
                "compiled_existing": compiled_existing,
                "changed": changed,
                "property_purged": False,
            }
        )
        self.entity_ordinal += 1
        self.entity_refs[row_key] = RunEntityRef(
            entity=_EntityEndpointRef(
                id=entity.id, project_id=entity.project_id, tenant_id=entity.tenant_id
            ),
            contribution_id=contribution_id,
            is_new=is_new,
        )

    def _load_entity_refs(self, row_keys: set[str]) -> dict[str, RunEntityRef]:
        if self.prior_outputs is not None:
            return self.prior_outputs.entity_refs(row_keys)
        assert self.scratch is not None
        return self.scratch.entity_refs(row_keys)

    def entity_ref(self, row_key: str) -> RunEntityRef | None:
        ref = self.entity_refs.get(row_key)
        if (
            ref is not None
            or (self.scratch is None and self.prior_outputs is None)
            or row_key in self.missing_entity_ref_keys
        ):
            return ref
        ref = self._load_entity_refs({row_key}).get(row_key)
        if ref is not None:
            self.entity_refs[row_key] = ref
        else:
            self.missing_entity_ref_keys.add(row_key)
        return ref

    def prefetch_entity_refs(self, row_keys: Iterable[str]) -> None:
        """Load scratch refs for keys this window will ask about."""

        if self.scratch is None and self.prior_outputs is None:
            return
        wanted = {
            key
            for key in row_keys
            if key not in self.entity_refs and key not in self.missing_entity_ref_keys
        }
        found = self._load_entity_refs(wanted)
        for row_key, ref in found.items():
            self.entity_refs.setdefault(row_key, ref)
        self.missing_entity_ref_keys.update(wanted - found.keys())

    def mark_changed_existing_entities(self, entity_ids: Iterable[uuid.UUID]) -> None:
        """Flag this window's compiled prior rows the set-based update changed."""

        mark_in_memory_changed_entities(self.pending_run_entities, entity_ids)

    def entity_id_windows(
        self,
        size: int,
        scope: Literal["all", "projection_refresh", "indexable"] = "all",
        *,
        distinct: bool = False,
        include_compiled_existing: bool = True,
    ) -> Iterable[list[uuid.UUID]]:
        if self.scratch is not None:
            return self.scratch.entity_id_windows(
                size,
                scope,
                distinct=distinct,
                include_compiled_existing=include_compiled_existing,
            )
        return in_memory_entity_id_windows(
            self.pending_run_entities,
            size,
            scope,
            distinct=distinct,
            include_compiled_existing=include_compiled_existing,
        )

    def entity_count_for_scope(
        self, scope: Literal["all", "projection_refresh", "indexable"] = "all"
    ) -> int:
        if self.scratch is not None:
            return self.scratch.count_entities(scope)
        return sum(len(window) for window in self.entity_id_windows(10_000, scope))

    def new_entity_ids(self, entity_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        ids = set(entity_ids)
        if not ids:
            return set()
        if self.scratch is not None:
            refs = self.scratch.new_entity_ids(ids)
            return refs
        return {
            row["entity_id"]
            for row in self.pending_run_entities
            if row["is_new"] and row["entity_id"] in ids
        }

    def mark_property_purged(self, entity_ids: Iterable[uuid.UUID]) -> None:
        ids = list(entity_ids)
        if self.scratch is not None:
            self.scratch.mark_property_purged(ids)
            return
        mark_in_memory_property_purged(self.pending_run_entities, ids)

    # -------------------------------------------------------- relationships
    def observe_relationship_key(self, relationship_key: str, assertion_id: uuid.UUID) -> bool:
        """Record a relationship observation; True when new for the run so far.

        Novelty against earlier windows is settled by the flush, which
        takes the count back for a pair a prior window already carried.
        """

        is_new = (
            relationship_key not in self.seen_relationship_keys
            and assertion_id not in self.seen_tabular_relationship_assertion_ids
        )
        self.seen_relationship_keys.add(relationship_key)
        self.seen_tabular_relationship_assertion_ids.add(assertion_id)
        if is_new:
            self.new_relationship_pairs.append((relationship_key, assertion_id))
            self.relationship_count += 1
        return is_new

    def observe_relationship_id(self, relationship_id: uuid.UUID) -> None:
        self.seen_relationship_ids.setdefault(relationship_id, False)

    def mark_new_relationship_ids(self, relationship_ids: Iterable[uuid.UUID]) -> None:
        for relationship_id in relationship_ids:
            self.seen_relationship_ids[relationship_id] = True

    def relationship_id_count(self, *, is_new: bool | None = None) -> int:
        if self.scratch is not None:
            return self.scratch.count_keys(KIND_RELATIONSHIP_ID, is_new=is_new)
        if is_new is None:
            return len(self.seen_relationship_ids)
        return sum(1 for created in self.seen_relationship_ids.values() if created is is_new)

    def edge_interval_stamped(self, key: tuple[uuid.UUID, uuid.UUID, str]) -> bool:
        encoded = stamped_edge_key(*key)
        if encoded in self.stamped_edge_keys or encoded in self.prefetched_stamped_edge_keys:
            return True
        if self.scratch is None or encoded in self.unstamped_edge_keys:
            return False
        # A key the window prefetch could not predict (a target resolved
        # through this run's own entities): one point lookup, memoized for
        # the window.
        if self.scratch.has_keys(KIND_STAMPED_EDGE, (encoded,)):
            self.prefetched_stamped_edge_keys.add(encoded)
            return True
        self.unstamped_edge_keys.add(encoded)
        return False

    def stamp_edge_interval(self, key: tuple[uuid.UUID, uuid.UUID, str]) -> None:
        self.stamped_edge_keys.add(stamped_edge_key(*key))

    def prefetch_stamped_edges(self, keys: Iterable[tuple[uuid.UUID, uuid.UUID, str]]) -> None:
        if self.scratch is None:
            return
        encoded = {stamped_edge_key(*key) for key in keys}
        encoded.difference_update(self.stamped_edge_keys, self.prefetched_stamped_edge_keys)
        encoded.difference_update(self.unstamped_edge_keys)
        if not encoded:
            return
        present = self.scratch.has_keys(KIND_STAMPED_EDGE, encoded)
        self.prefetched_stamped_edge_keys.update(present)
        self.unstamped_edge_keys.update(encoded - present)

    def defer_self_relationship(
        self,
        *,
        mapping_ordinal: int,
        target_row_key: str,
        payload: dict[str, Any],
    ) -> None:
        self.pending_deferred_self_relationships.append(
            {
                "ordinal": self.deferred_ordinal,
                "mapping_ordinal": mapping_ordinal,
                "target_row_key": target_row_key,
                "payload": payload,
            }
        )
        self.deferred_ordinal += 1

    def prefetch_unmaterialized_rows(self, row_keys: Iterable[str]) -> None:
        if self.scratch is None:
            return
        self.prefetched_unmaterialized_row_keys.update(
            self.scratch.has_keys(KIND_UNMATERIALIZED_ROW, row_keys)
        )

    def first_unmaterialized_row(self, row_key: str) -> bool:
        """Record a missing aggregate identity; true only on its first sight."""

        if (
            row_key in self.unmaterialized_row_keys
            or row_key in self.prefetched_unmaterialized_row_keys
        ):
            return False
        self.unmaterialized_row_keys.add(row_key)
        return True

    def pending_scratch_item_count(self) -> int:
        relationship_facts = len(self.seen_relationship_ids)
        if self.relationship_ledger_mode != "bundled":
            relationship_facts += len(self.seen_relationship_keys) + len(
                self.seen_tabular_relationship_assertion_ids
            )
        return (
            len(self.pending_run_entities)
            + len(self.seen_entity_keys)
            + len(self.pending_deferred_self_relationships)
            + relationship_facts
            + len(self.stamped_edge_keys)
            + len(self.unmaterialized_row_keys)
            + len(self.unresolved_targets.pending_keys)
            + len(self.pending_tabular_contributions)
            + len(self.pending_tabular_contribution_values)
        )

    def flush_scratch(self) -> None:
        """Move the window's cross-batch facts to the scratch ledgers."""

        scratch = self.scratch
        if scratch is None:
            return
        scratch.write_entities(self.pending_run_entities)
        materialized_row_keys = {row["row_key"] for row in self.pending_run_entities}
        # Entity refs already identify their evidence. Include other emitted
        # source contributions in the same generation, without duplicating it.
        entity_contribution_ids = {row["contribution_id"] for row in self.pending_run_entities}
        extra_contribution_ids = (
            {row.id for row in self.pending_tabular_contributions}
            | {row["id"] for row in self.pending_tabular_contribution_values}
        ) - entity_contribution_ids
        key_sets = {
            KIND_CONTRIBUTION_ID: {str(value): False for value in extra_contribution_ids},
            KIND_ENTITY_KEY: {
                key: False for key in self.seen_entity_keys if key not in materialized_row_keys
            },
            KIND_STAMPED_EDGE: {key: False for key in self.stamped_edge_keys},
            KIND_UNMATERIALIZED_ROW: {key: False for key in self.unmaterialized_row_keys},
            KIND_UNRESOLVED_TARGET: dict.fromkeys(self.unresolved_targets.pending_keys, False),
        }
        if self.relationship_ledger_mode != "bundled":
            key_sets.update(
                {
                    KIND_RELATIONSHIP_KEY: {key: False for key in self.seen_relationship_keys},
                    KIND_ASSERTION_ID: {
                        str(value): False for value in self.seen_tabular_relationship_assertion_ids
                    },
                }
            )
        key_sets[KIND_RELATIONSHIP_ID] = {
            str(key): value for key, value in self.seen_relationship_ids.items()
        }
        inserted = scratch.write_key_sets(key_sets)
        if self.relationship_ledger_mode != "bundled":
            inserted_keys = inserted.get(KIND_RELATIONSHIP_KEY, set())
            inserted_assertions = inserted.get(KIND_ASSERTION_ID, set())
            for relationship_key, assertion_id in self.new_relationship_pairs:
                if (
                    relationship_key not in inserted_keys
                    or str(assertion_id) not in inserted_assertions
                ):
                    self.relationship_count -= 1
        scratch.write_deferred_edges(self.pending_deferred_self_relationships)
        self.pending_run_entities.clear()
        self.seen_entity_keys.clear()
        self.entity_refs.clear()
        self.missing_entity_ref_keys.clear()
        self.pending_deferred_self_relationships.clear()
        self.seen_relationship_keys.clear()
        self.seen_tabular_relationship_assertion_ids.clear()
        self.seen_relationship_ids.clear()
        self.new_relationship_pairs.clear()
        self.stamped_edge_keys.clear()
        self.prefetched_stamped_edge_keys.clear()
        self.unstamped_edge_keys.clear()
        self.unmaterialized_row_keys.clear()
        self.prefetched_unmaterialized_row_keys.clear()
        self.unresolved_targets.pending_keys.clear()

    def has_pending_writes(self) -> bool:
        return bool(
            self.pending_run_entities
            or self.seen_entity_keys
            or self.pending_deferred_self_relationships
            or self.seen_relationship_keys
            or self.seen_tabular_relationship_assertion_ids
            or self.seen_relationship_ids
            or self.stamped_edge_keys
            or self.unmaterialized_row_keys
            or self.unresolved_targets.pending_keys
            or self.materialized_entities
            or self.pending_relationship_ids
            or self.pending_entity_property_provenance
            or self.pending_relationship_property_provenance
            or self.pending_entity_lineage
            or self.pending_new_entities
            or self.pending_new_entity_values
            or self.pending_existing_entity_update_values
            or self.pending_new_relationships
            or self.pending_new_relationship_values
            or self.pending_relationship_contributions
            or self.pending_relationship_contribution_values
            or self.pending_tabular_relationship_assertion_values
            or self.pending_tabular_relationship_bundle_values
            or self.pending_relationship_contribution_updates
            or self.pending_tabular_contributions
            or self.pending_tabular_contribution_values
            or self.pending_identifier_claim_values
            or self.pending_reused_identifier_claim_values
        )

    def pending_write_item_count(self) -> int:
        """Approximate buffered write cardinality for bounded drain decisions.

        Several lists are alternate database representations of the same
        relationship, so this deliberately counts them all.  Crossing the
        limit early costs one extra batch; crossing it late can retain an
        unbounded fanout in Python.
        """

        bundled_edges = sum(
            len(value.get("relationship_ids") or ())
            for value in self.pending_tabular_relationship_bundle_values
        )
        return (
            self.pending_scratch_item_count()
            + len(self.materialized_entities)
            + len(self.pending_relationship_ids)
            + len(self.pending_entity_property_provenance)
            + len(self.pending_relationship_property_provenance)
            + len(self.pending_entity_lineage)
            + len(self.pending_new_entities)
            + len(self.pending_new_entity_values)
            + len(self.pending_existing_entity_update_values)
            + len(self.pending_new_relationships)
            + len(self.pending_new_relationship_values)
            + len(self.pending_relationship_contributions)
            + len(self.pending_relationship_contribution_values)
            + len(self.pending_tabular_relationship_assertion_values)
            + len(self.pending_tabular_relationship_bundle_values)
            + bundled_edges
            + len(self.pending_relationship_contribution_updates)
            + len(self.pending_tabular_contributions)
            + len(self.pending_tabular_contribution_values)
            + len(self.pending_identifier_claim_values)
            + len(self.pending_reused_identifier_claim_values)
        )

    def clear_pending_writes(self) -> None:
        """Release the heavyweight state persisted by one row batch."""
        from backend.modules.ontology.tabular_mapping.materialization.state_buffers import (
            clear_pending_row_writes,
        )

        clear_pending_row_writes(self)
