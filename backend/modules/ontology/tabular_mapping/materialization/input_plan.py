"""Choose exact affected inputs before any ontology output is written."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import Any

import pyarrow as pa
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.storage.tiered_read import TieredRowStream, open_row_stream
from backend.core.tables.transactions.changes import (
    ExactChanges,
    FullSnapshotRequired,
    open_transaction_changes,
)
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.inferred_relationships.candidates import enabled_relationship_types
from backend.modules.ontology.projection.materialization_baseline import (
    certified_incremental_baseline,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import (
    AffectedRowScope,
    cleanup_scope_intact,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    ScratchReservationCapacityError,
)
from backend.modules.ontology.tabular_mapping.materialization.selected_source import (
    SelectedSource,
    SelectedSourceCapacityError,
)
from backend.modules.ontology.tabular_mapping.materialization.unique_identity_delta import (
    certified_unique_source,
    collect_direct_delta,
)


@dataclass
class MaterializationInput:
    stream: TieredRowStream
    selected: SelectedSource | None = None
    index_builder: Any = None

    def seed_scope(self, scratch: RunScratch | None) -> AffectedRowScope | None:
        """Seed after resume adopts its final generation, including deleted keys."""
        self.publish_indexes()
        if self.selected is None:
            return None
        if scratch is None:
            raise RuntimeError("incremental materialization requires a durable affected scope")
        for keys in self.selected.key_batches():
            scratch.write_keys("affected_row_key", dict.fromkeys(keys, False))
        return AffectedRowScope(scratch.run_id, scratch.generation)

    def publish_indexes(self) -> None:
        if self.index_builder is not None:
            self.index_builder.publish()


def _has_prior_identities(
    session: Session, mapping: TabularOntologyMapping, selected: SelectedSource
) -> bool:
    return any(_prior_keys_exist(session, mapping, keys) for keys in selected.key_batches())


def _prior_keys_exist(session: Session, mapping: TabularOntologyMapping, keys: list[str]) -> bool:
    contribution = EntityTabularContribution
    if keys:
        if (
            session.exec(
                select(col(contribution.id))
                .where(
                    col(contribution.mapping_id) == mapping.id,
                    col(contribution.project_id) == mapping.project_id,
                    col(contribution.tenant_id).is_not_distinct_from(mapping.tenant_id),
                    owned_by_clause(contribution, mapping.project_branch_id),
                    col(contribution.relationship_id).is_(None),
                    col(contribution.row_key).in_(keys),
                )
                .limit(1)
            ).first()
            is not None
        ):
            return True
    return False


def _collect_keys(
    changes: ExactChanges,
    selected: SelectedSource,
    validation: MappingValidation,
    row_key: Callable[[dict[str, Any]], str | None],
    index_builder: Any = None,
) -> bool:
    for batch in changes.iter_batches():
        selected.check()
        if index_builder is not None:
            index_builder.observe_change(batch, changes.arrow_schema)
        keys = [row_key(row) for row in batch.rows if validation.row_matches(row)]
        if None in keys:
            # Preserve the full materializer's failed-row reporting and retention.
            return False
        selected.add_keys([key for key in keys if key is not None])
    return True


@contextmanager
def open_materialization_input(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    check: Callable[[], None],
    include_inferred_relationships: bool,
    source_metrics: dict[str, float] | None = None,
    execution_datatable: DataTable | None = None,
    progress_callback: Any = None,
) -> Iterator[MaterializationInput]:
    """Full reconciliation is explicit when exact incremental evidence is absent."""
    if source_metrics is None:
        source_metrics = {}
    baseline = None
    reason = "no_certified_baseline"
    prior_plan = (run.execution_options or {}).get("input_delta") or {}
    saved_full = prior_plan.get("selection_mode") == "full"
    if saved_full:
        reason = prior_plan.get("reason") or "resuming_full_reconciliation"
    if not saved_full and session.get_bind().dialect.name == "postgresql":
        baseline = certified_incremental_baseline(
            session, run=run, mapping=mapping, datatable=datatable
        )
        if baseline is not None and not cleanup_scope_intact(session, run):
            baseline, reason = None, "lost_cleanup_scope"
    if INTERNAL_ROW_ID_COLUMN in validation.identity_columns:
        baseline, reason = None, "internal_identity_requires_full_source"
    if (
        baseline is not None
        and include_inferred_relationships
        and enabled_relationship_types(
            session, tenant_id=mapping.tenant_id, project_id=mapping.project_id
        )
    ):
        baseline, reason = None, "global_inference_requires_full_source"

    builder = None

    @contextmanager
    def full_stream():
        with open_row_stream(
            session,
            execution_datatable if execution_datatable is not None else datatable,
            transaction_id=run.source_transaction_id,
            include_internal_columns=INTERNAL_ROW_ID_COLUMN in validation.identity_columns,
            row_filter=validation.row_predicates,
            source_metrics=source_metrics,
        ) as stream:
            if builder is not None and stream.set_physical_batch_observer is not None:
                stream.set_physical_batch_observer(builder.observe)
            yield stream

    with ExitStack() as index_stack, ExitStack() as stack:
        if (
            session.get_bind().dialect.name == "postgresql"
            and datatable.storage_format == STORAGE_FORMAT_NATIVE
            and INTERNAL_ROW_ID_COLUMN not in validation.identity_columns
        ):
            from .identity_file_index import IdentityFileIndexBuilder

            try:
                builder = IdentityFileIndexBuilder(
                    session,
                    table=datatable,
                    run=run,
                    validation=validation,
                    progress_callback=progress_callback,
                    metrics=source_metrics,
                )
                index_stack.callback(builder.close)
            except ScratchReservationCapacityError:
                source_metrics["identity_index_capacity_fallback"] = 1
        if baseline is not None:
            assert baseline.source_transaction_id is not None
            assert run.source_transaction_id is not None
            change_stack = stack.enter_context(ExitStack())
            try:
                changes = change_stack.enter_context(
                    open_transaction_changes(
                        session,
                        datatable=datatable,
                        from_transaction_id=baseline.source_transaction_id,
                        to_transaction_id=run.source_transaction_id,
                        columns=None,
                        cancellation_check=check,
                    )
                )
            except ScratchReservationCapacityError:
                changes = FullSnapshotRequired("change_evidence_exceeds_scratch_capacity")
            if isinstance(changes, ExactChanges):
                prepared = None
                try:
                    selected = SelectedSource(check=check)
                    stack.callback(selected.close)

                    def key_for(row: dict[str, Any]) -> str | None:
                        return _safe_row_key(
                            datatable_id=datatable.id, validation=validation, row=row
                        )

                    if _collect_keys(changes, selected, validation, key_for, builder):
                        if builder is not None:
                            builder.publish()
                        prior_plan = (run.execution_options or {}).get("input_delta") or {}
                        same_plan = prior_plan.get("baseline_run_id") == str(
                            baseline.id
                        ) and prior_plan.get("to_transaction_id") == str(run.source_transaction_id)
                        new_only = changes.pure_append and (
                            prior_plan.get("selection_mode") == "new_identities"
                            if same_plan
                            else not _has_prior_identities(session, mapping, selected)
                        )
                        metrics_before = dict(source_metrics or {})
                        unique_baseline = certified_unique_source(baseline)
                        direct = (
                            not new_only
                            and unique_baseline
                            and collect_direct_delta(
                                changes,
                                selected,
                                validation,
                                key_for,
                                lambda keys: (
                                    False
                                    if same_plan
                                    and prior_plan.get("selection_mode") == "direct_identities"
                                    else _prior_keys_exist(session, mapping, keys)
                                ),
                            )
                        )
                        indexed = False
                        if direct:
                            columns = changes.arrow_schema.names
                        elif new_only:
                            for batch in changes.iter_batches():
                                selected.check()
                                rows = [row for row in batch.rows if validation.row_matches(row)]
                                if rows:
                                    selected.append(
                                        pa.Table.from_pylist(rows, schema=changes.arrow_schema)
                                    )
                            columns = changes.arrow_schema.names
                        else:
                            from .indexed_source import collect_indexed_source

                            indexed = collect_indexed_source(
                                session,
                                table=datatable,
                                transaction_id=run.source_transaction_id,
                                validation=validation,
                                changes=changes,
                                selected=selected,
                                metrics=source_metrics,
                            )
                            if indexed:
                                columns = changes.arrow_schema.names
                            else:
                                with full_stream() as current:
                                    columns = current.columns
                                    selected.collect(
                                        current,
                                        identity_columns=validation.identity_columns,
                                        row_key=key_for,
                                    )
                        run.execution_options = {
                            **(run.execution_options or {}),
                            "input_delta": {
                                **prior_plan,
                                "baseline_run_id": str(baseline.id),
                                "from_transaction_id": str(baseline.source_transaction_id),
                                "to_transaction_id": str(run.source_transaction_id),
                                "selection_mode": (
                                    "direct_identities"
                                    if direct
                                    else (
                                        "new_identities"
                                        if new_only
                                        else (
                                            "indexed_identities"
                                            if indexed
                                            else "affected_identities"
                                        )
                                    )
                                ),
                                "identity_index_fallback": (
                                    (
                                        "non_native_storage"
                                        if source_metrics.get("identity_index_storage_fallback")
                                        else "incomplete_file_coverage"
                                    )
                                    if not (direct or new_only or indexed)
                                    else None
                                ),
                                "decoded_index_rows": source_metrics.get(
                                    "identity_index_decoded_rows", 0
                                ),
                                "downloaded_index_bytes": source_metrics.get(
                                    "identity_index_downloaded_bytes", 0
                                ),
                                "unique_baseline": unique_baseline,
                                "inserted_source_rows": changes.inserted_rows,
                                "deleted_source_rows": changes.deleted_rows,
                                "selected_source_rows": selected.count,
                                "downloaded_bytes": changes.downloaded_bytes,
                                "decoded_change_rows": changes.decoded_data_rows,
                                "schema_acquisition_bytes": changes.schema_acquisition_bytes,
                                "decoded_snapshot_rows": (
                                    (source_metrics or {}).get("decode_rows", 0)
                                    - metrics_before.get("decode_rows", 0)
                                ),
                                "downloaded_snapshot_bytes": (
                                    (source_metrics or {}).get("compressed_bytes_fetched", 0)
                                    - metrics_before.get("compressed_bytes_fetched", 0)
                                ),
                                "verification": "effective_only_after_successful_completion",
                            },
                        }
                        prepared = MaterializationInput(
                            selected.stream(
                                columns=columns,
                                schema=changes.arrow_schema,
                                snapshot_token=(
                                    f"delta:{baseline.id}:{run.source_transaction_id}:"
                                    f"{'direct' if direct else ('new' if new_only else 'affected')}"
                                ),
                            ),
                            selected,
                            builder,
                        )
                    else:
                        reason = "changed_row_has_invalid_identity"
                except (SelectedSourceCapacityError, ScratchReservationCapacityError):
                    reason = "affected_input_exceeds_scratch_capacity"
                if prepared is not None:
                    change_stack.close()
                    # Consumer failures must propagate, never enter a full-source
                    # fallback after any ontology output has been written.
                    yield prepared
                    return
            else:
                reason = changes.reason
        # Free delta blobs and selection storage before admitting the full input.
        stack.close()
        run.execution_options = {
            **(run.execution_options or {}),
            "input_delta": {"selection_mode": "full", "reason": reason},
        }
        with full_stream() as stream:
            yield MaterializationInput(stream, index_builder=builder)
