"""Durable batching for aggregate relationship observations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_staging import (
    stage_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.batching import (
        MaterializedRowBatchWriter,
    )


def drain_relationship_batch(
    writer: MaterializedRowBatchWriter,
    result: MaterializedRows,
) -> None:
    """Durably stage an aggregate relationship window without row writes.

    The aggregate relationship pass runs after the entity pass. Its compiled
    path produces only bundle observations and run-scoped relationship keys;
    invoking the full row insert pipeline on every window is unnecessary. The
    same transaction boundary and lease checkpoint are retained so a crash
    replays only the uncommitted source window. Any other pending output takes
    the complete drain path instead of being dropped.
    """

    if not result.has_pending_writes():
        return
    if (
        result.relationship_ledger_mode != "bundled"
        or writer.scratch is None
        or any(
            (
                result.pending_run_entities,
                result.pending_deferred_self_relationships,
                result.materialized_entities,
                result.pending_new_entities,
                result.pending_new_entity_values,
                result.pending_existing_entity_update_values,
                result.pending_new_relationships,
                result.pending_new_relationship_values,
                result.pending_new_relationship_edges,
                result.pending_relationship_contributions,
                result.pending_relationship_contribution_values,
                result.pending_tabular_relationship_assertion_values,
                result.pending_tabular_contributions,
                result.pending_tabular_contribution_values,
                result.pending_identifier_claim_values,
                result.pending_relationship_contribution_updates,
                result.pending_entity_property_provenance,
                result.pending_relationship_property_provenance,
                result.pending_entity_lineage,
            )
        )
    ):
        writer.drain(result)
        return

    scratch = writer.scratch
    assert scratch is not None
    if result.pending_tabular_relationship_bundle_values:
        writer._time(
            "relationship_bundle_scratch_write",
            lambda: stage_relationship_bundle_observations(
                writer.session,
                result.pending_tabular_relationship_bundle_values,
                run_id=writer.run.id,
                generation=scratch.generation,
            ),
            items=len(result.pending_tabular_relationship_bundle_values),
        )

    # Every observed id is represented by the staged bundle. Mark it created
    # before flushing the run-key ledger so resume/finalization retain the
    # same counts as the full drain.
    result.mark_new_relationship_ids(
        relationship_id
        for bundle in result.pending_tabular_relationship_bundle_values
        for relationship_id in bundle["relationship_ids"]
    )
    scratch_items = result.pending_scratch_item_count()
    if scratch_items:
        writer._time("run_scratch_write", result.flush_scratch, items=scratch_items)
    writer._persist_stage_timings()
    if writer.phase_checkpoint is not None:
        writer._time("phase_commit.relationship_bundles", writer.phase_checkpoint)
    result.clear_pending_writes()


__all__ = ["drain_relationship_batch"]
