"""Keep a mapping's last results when its rows have not changed.

A pipeline that rewrites a table every 15 minutes gave every mapping on it a
new source transaction each time, so all of them reloaded, one after another,
even when only one mapping's rows had changed. A transform that stamps each
row with the time it ran changes the table on every run, so the whole-table
check in ``commit_snapshot`` cannot help.

A run therefore digests exactly the rows its full read would see: its
mapping's row filter over its source transaction, in order, every column the
read exposes. When an automatic run's digest equals the one recorded by the
mapping's last completed load, and nothing else that shapes the output has
changed since (the mapping, the source schema, the output options, the
loads of the mappings its relationships point at), the run completes at once
and records the load whose results it stands for. Nothing is written to the
graph. Its source rows' evidence keeps pointing at that load's transaction,
whose rows are the same and stay readable.

A person's request, a rebuild, a repair or a relationship refresh always
runs. So does a time-series mapping, whose cache proof names its source
transaction, and a run over ``materialization_unchanged_input_max_rows``
source rows, where the second read would cost more than it could save.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import owned_by_label_clause
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.transactions.fingerprint import typed_cell
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_schemas import (
    INPUT_DIGEST_OPTION,
    UNCHANGED_INPUT_OF_OPTION,
    kept_origin,
)
from backend.modules.ontology.projection.materialization_baseline import (
    RELATIONSHIP_REFRESH_OPTION,
    completed_output_still_current,
    has_intervening_materialization_attempt,
    not_superseded_attempt,
)
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import input_plan
from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
    CACHE_REPAIR_PARENT,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)

_Run = TabularOntologyMaterializationRun
#: Bumped whenever the encoding changes, so no old digest ever matches a new one.
_DIGEST_VERSION = b"lodge-mapping-input-v1"
_DEPENDENCIES = "relationship_dependency_fingerprint"


def input_digest(
    session: Session,
    *,
    run: _Run,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
) -> str | None:
    """Digest of the rows a full read of ``run``'s source would yield, or None.

    None when no later run could use it: a time-series mapping never keeps a
    load, and neither does a run over the row limit.

    The read is the one ``open_materialization_input`` makes in full mode:
    the same transaction, row filter and internal columns. ``__row_id`` is
    minted afresh on every snapshot, so it counts only when the mapping's
    identity uses it, and then no two snapshots ever match.
    """

    limit = int(settings.materialization_unchanged_input_max_rows)
    if (
        limit <= 0
        or run.source_transaction_id is None
        or (mapping.mapping_config or {}).get("aggregation") == "time_series"
    ):
        return None
    digest = hashlib.sha256(_DIGEST_VERSION)
    # The full read's own reader, so the digest covers exactly what it reads.
    with input_plan.open_row_stream(
        session,
        datatable,
        transaction_id=run.source_transaction_id,
        include_internal_columns=INTERNAL_ROW_ID_COLUMN in validation.identity_columns,
        row_filter=validation.row_predicates,
    ) as stream:
        if stream.row_count is None or stream.row_count > limit:
            return None
        iter_columns = stream.iter_columns
        if iter_columns is None:
            raise RuntimeError("row stream did not provide column batches")
        columns = list(stream.columns)
        _update(digest, json.dumps(columns).encode())
        for batch in iter_columns(columns):
            for row in batch:
                _update(digest, "\x1f".join(typed_cell(value) for value in row).encode())
    return digest.hexdigest()


def unchanged_load(
    session: Session,
    *,
    run: _Run,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    digest: str,
) -> tuple[_Run, list[dict[str, Any]]] | None:
    """The completed load ``run`` may stand on, and the dependencies it saw.

    ``datatable`` is the mapping's table (not a branch's execution copy):
    prior loads are recorded against it.
    """

    options = run.execution_options or {}
    if (
        str(options.get("trigger_kind") or "manual") == "manual"
        or options.get("force_rebuild")
        or options.get("include_inferred_relationships")
        or RELATIONSHIP_REFRESH_OPTION in options
        or CACHE_REPAIR_PARENT in options
        or "input_delta" in options
        or int(run.attempt_count or 0) > 1
        or session.get(TabularMaterializationRunCursor, run.id) is not None
        or session.get(TabularMaterializationPreparationCursor, run.id) is not None
    ):
        return None
    prior = _latest_completed(session, run=run, mapping=mapping, datatable=datatable)
    if (
        prior is None
        or (prior.execution_options or {}).get(INPUT_DIGEST_OPTION) != digest
        or bool(prior.failures)
        or run.schema_fingerprint != mapping.schema_fingerprint
        or has_intervening_materialization_attempt(session, baseline=prior, run=run)
    ):
        return None
    with selected_branch_scope(run.project_branch_id):
        dependencies = relationship_dependency_fingerprint(session, mapping=mapping)
    if any(dependency.get("latest_run_status") != "completed" for dependency in dependencies):
        return None
    requested = {**options, _DEPENDENCIES: dependencies}
    if not completed_output_still_current(prior, mapping=mapping, requested_options=requested):
        return None
    return prior, dependencies


def keep_unchanged_load(
    session: Session,
    *,
    run: _Run,
    prior: _Run,
    dependencies: list[dict[str, Any]],
    deferred_terminal_state: MaterializationTerminalState | None,
) -> _Run:
    """Complete ``run`` with ``prior``'s results, writing nothing to the graph.

    ``run`` already records its input digest.
    """

    origin = kept_origin(prior.execution_options) or {
        "run_id": str(prior.id),
        "source_transaction_id": str(prior.source_transaction_id),
    }
    options = {
        key: value for key, value in (run.execution_options or {}).items() if key != _DEPENDENCIES
    }
    if dependencies:
        options[_DEPENDENCIES] = dependencies
    options[UNCHANGED_INPUT_OF_OPTION] = origin
    run.execution_options = options
    run.row_count = prior.row_count
    run.entity_count = prior.entity_count
    run.relationship_count = prior.relationship_count
    run.unresolved_target_count = prior.unresolved_target_count
    run.failed_row_count = 0
    run.failures = []
    if deferred_terminal_state is None:
        # Synchronous callers terminalize in their own transaction, as
        # ``record_materialization_completion`` does.
        run.status = "completed"
        run.stage = "completed"
        run.completed_at = utcnow()
        run.rows_processed = int(run.row_count or 0)
        run.rows_total = int(run.row_count or 0)
        run.error = None
    else:
        deferred_terminal_state.record("completed")
    session.add(run)
    session.flush()
    return run


def kept_unchanged_load(run: _Run | None) -> bool:
    """Whether ``run`` completed by keeping an earlier load's results."""

    return run is not None and kept_origin(run.execution_options) is not None


def output_origin(session: Session, run: _Run) -> _Run:
    """The load whose outputs ``run`` stands for: itself unless it kept one.

    Its property index and graph outputs belong to that load.
    """

    kept = kept_origin(run.execution_options)
    if kept is None:
        return run
    origin = session.get(_Run, uuid.UUID(str(kept["run_id"])))
    if origin is None or origin.mapping_id != run.mapping_id:
        raise ValueError(f"materialization run {run.id} names a kept load that does not exist")
    return origin


def _latest_completed(
    session: Session,
    *,
    run: _Run,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
) -> _Run | None:
    return session.exec(
        select(_Run)
        .where(
            _Run.mapping_id == mapping.id,
            _Run.datatable_id == datatable.id,
            _Run.project_id == mapping.project_id,
            col(_Run.tenant_id).is_not_distinct_from(mapping.tenant_id),
            owned_by_label_clause(_Run, run.project_branch_id),
            _Run.status == "completed",
            col(_Run.completed_at).is_not(None),
            _Run.id != run.id,
            not_superseded_attempt(),
        )
        .order_by(col(_Run.started_at).desc(), col(_Run.id).desc())
        .limit(1)
        # The branch is bound explicitly above, whatever the caller's scope.
        .execution_options(include_all_project_branches=True)
    ).first()


def _update(digest: Any, encoded: bytes) -> None:
    digest.update(len(encoded).to_bytes(8, "big"))
    digest.update(encoded)


__all__ = [
    "input_digest",
    "keep_unchanged_load",
    "kept_unchanged_load",
    "output_origin",
    "unchanged_load",
]
