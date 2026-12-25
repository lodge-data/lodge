"""Governed reassignment of persisted observations to ontology identities."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pandas as pd
from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.security.sql_safety import quote_ident
from backend.core.tables.duckdb import query_datatable
from backend.core.tables.transactions import commit_upsert
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.observations.mapping_bindings import apply_observation_bindings
from backend.modules.ontology.tabular_mapping.common import _json_safe
from backend.modules.ontology.tabular_mapping.service import (
    materialize_tabular_ontology_mapping,
)


@dataclass(frozen=True)
class ObservationIdentityCorrection:
    transaction_id: uuid.UUID
    datatable_id: uuid.UUID
    mapping_id: uuid.UUID
    corrected_row_count: int
    prior_identity: dict[str, Any]
    corrected_identity: dict[str, Any]
    spatial_projection_count: int
    state_observation_count: int


def correct_observation_identity(
    session: Session,
    *,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    mapping_id: uuid.UUID,
    source_match: dict[str, Any],
    expected_current_identity: dict[str, Any],
    corrected_identity: dict[str, Any],
    expected_row_count: int,
    reason: str,
    actor_id: uuid.UUID | None,
    progress_callback: Callable[[str, int | None, int | None], None] | None = None,
    cancellation_check: Callable[[], None] | None = None,
) -> ObservationIdentityCorrection:
    """Reassign an exact, asserted source cohort without deleting evidence.

    The correction is a normal immutable DataTable transaction. Materialized
    entities and approved observation bindings are rebuilt from the new live
    head, while the prior transaction and raw upstream evidence remain intact.
    Calling this function again with the identities reversed is the rollback.
    """

    if expected_row_count <= 0:
        raise ValueError("expected_row_count must be positive")
    clean_reason = reason.strip()
    if not clean_reason:
        raise ValueError("an observation identity correction requires a reason")
    if len(clean_reason) > 2_000:
        raise ValueError("observation identity correction reason exceeds 2000 characters")

    _check_cancelled(cancellation_check)
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError("project not found")
    datatable = visible_scoped_row_or_none(session, DataTable, datatable_id)
    mapping = visible_scoped_row_or_none(session, TabularOntologyMapping, mapping_id)
    if datatable is None or datatable.project_id != project.id:
        raise ValueError("observation DataTable not found in the selected project")
    if (
        mapping is None
        or mapping.project_id != project.id
        or mapping.datatable_id != datatable.id
        or mapping.tenant_id != project.tenant_id
        or datatable.tenant_id != project.tenant_id
        or mapping.project_branch_id != datatable.project_branch_id
        or mapping.status != "active"
    ):
        raise ValueError("active observation mapping not found for the selected DataTable")

    columns = _column_names(datatable)
    source_columns = list(datatable.pk_columns or [])
    if not source_columns:
        raise ValueError("observation corrections require source row identity columns")
    if not source_match or not set(source_match) <= set(source_columns):
        raise ValueError("source_match must use a non-empty subset of source identity columns")
    identity_columns = _identity_columns(mapping)
    overlap = set(identity_columns) & set(source_columns)
    if overlap:
        raise ValueError(
            "observation identity correction requires resolver identity columns "
            "separate from source row identity columns; overlapping columns: "
            + ", ".join(sorted(overlap))
        )
    if set(expected_current_identity) != set(identity_columns):
        raise ValueError("expected_current_identity must specify every ontology identity column")
    if set(corrected_identity) != set(identity_columns):
        raise ValueError("corrected_identity must specify every ontology identity column")
    if corrected_identity == expected_current_identity:
        raise ValueError("corrected_identity must differ from the current ontology identity")
    if not set(source_match | expected_current_identity | corrected_identity) <= columns:
        raise ValueError("observation correction references a column absent from the DataTable")

    matched = _query_rows(
        session,
        datatable=datatable,
        columns=columns,
        filters={**source_match, **expected_current_identity},
    )
    if len(matched) != expected_row_count:
        raise ValueError(
            "observation correction matched "
            f"{len(matched)} rows; expected exactly {expected_row_count}"
        )
    _report(progress_callback, "source_cohort_validated", 1, 4)
    _check_cancelled(cancellation_check)
    corrected = matched.copy()
    for column, value in corrected_identity.items():
        corrected[column] = value

    parent_transaction_id = datatable.live_transaction_id
    audit_source_match = _json_safe(source_match)
    audit_prior_identity = _json_safe(expected_current_identity)
    audit_corrected_identity = _json_safe(corrected_identity)
    idempotency_key = _correction_key(
        datatable_id=datatable.id,
        parent_transaction_id=parent_transaction_id,
        source_match=source_match,
        expected_current_identity=expected_current_identity,
        corrected_identity=corrected_identity,
        reason=clean_reason,
    )
    committed = commit_upsert(
        session,
        datatable_id=datatable.id,
        df=corrected,
        schema_snapshot=list(datatable.columns or []),
        idempotency_key=idempotency_key,
        key_columns=source_columns,
        committed_by=actor_id,
        message=f"Observation identity correction: {clean_reason}",
        materialization_context={
            "source": "observation_identity_correction",
            "reason": clean_reason,
            "mapping_id": str(mapping.id),
            "source_match": audit_source_match,
            "prior_identity": audit_prior_identity,
            "corrected_identity": audit_corrected_identity,
        },
        cancellation_check=cancellation_check,
    )
    _report(progress_callback, "source_transaction_written", 2, 4)
    _check_cancelled(cancellation_check)

    def materialization_progress(
        stage: str,
        rows_processed: int | None,
        rows_total: int | None,
    ) -> None:
        _check_cancelled(cancellation_check)
        _report(
            progress_callback,
            f"materializing_{stage}",
            rows_processed,
            rows_total,
        )

    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        include_inferred_relationships=False,
        materialization_context={
            "source": "observation_identity_correction",
            "transaction_id": str(committed.transaction_id),
            "reason": clean_reason,
        },
        projection_trigger_kind="observation_identity_correction",
        progress_callback=materialization_progress,
    )
    if run.status != "completed":
        raise RuntimeError(f"corrected observation materialization {run.id} did not complete")

    binding_result = apply_observation_bindings(
        session,
        project=project,
        datatable=datatable,
        mapping=mapping,
        frame=corrected,
        actor_id=actor_id,
    )
    _report(progress_callback, "observation_bindings_rebuilt", 3, 4)
    _check_cancelled(cancellation_check)
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            verb="ontology.observation.identity_corrected",
            asset_kind="datatable",
            asset_id=datatable.id,
            project_id=project.id,
            payload={
                "transaction_id": str(committed.transaction_id),
                "parent_transaction_id": (
                    str(parent_transaction_id) if parent_transaction_id is not None else None
                ),
                "mapping_id": str(mapping.id),
                "source_match": audit_source_match,
                "prior_identity": audit_prior_identity,
                "corrected_identity": audit_corrected_identity,
                "corrected_row_count": len(corrected),
                "reason": clean_reason,
            },
        ),
    )
    _report(progress_callback, "audit_recorded", 4, 4)
    return ObservationIdentityCorrection(
        transaction_id=committed.transaction_id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        corrected_row_count=len(corrected),
        prior_identity=dict(expected_current_identity),
        corrected_identity=dict(corrected_identity),
        spatial_projection_count=binding_result.spatial_projection_count,
        state_observation_count=binding_result.state_observation_count,
    )


def _check_cancelled(cancellation_check: Callable[[], None] | None) -> None:
    if cancellation_check is not None:
        cancellation_check()


def _report(
    progress_callback: Callable[[str, int | None, int | None], None] | None,
    stage: str,
    completed: int | None,
    total: int | None,
) -> None:
    if progress_callback is not None:
        progress_callback(stage, completed, total)


def _column_names(datatable: DataTable) -> set[str]:
    names = {
        str(column.get("name"))
        for column in datatable.columns or []
        if isinstance(column, dict) and column.get("name")
    }
    if not names:
        raise ValueError("observation DataTable has no declared columns")
    return names


def _identity_columns(mapping: TabularOntologyMapping) -> list[str]:
    raw = (mapping.mapping_config or {}).get("identity_columns")
    if not isinstance(raw, list) or not raw or not all(isinstance(item, str) for item in raw):
        raise ValueError("observation mapping has invalid identity_columns")
    return list(raw)


def _query_rows(
    session: Session,
    *,
    datatable: DataTable,
    columns: set[str],
    filters: dict[str, Any],
) -> pd.DataFrame:
    selected = ", ".join(quote_ident(column) for column in sorted(columns))
    predicates = " AND ".join(f"{quote_ident(column)} IS NOT DISTINCT FROM ?" for column in filters)
    result = query_datatable(
        session,
        datatable,
        # Values remain bound parameters; identifiers come only from the
        # declared DataTable schema and pass through the central SQL quoter.
        f"SELECT {selected} FROM dt WHERE {predicates}",  # nosec B608  # noqa: S608
        params=list(filters.values()),
        load_spatial=False,
    )
    return pd.DataFrame(result.rows, columns=list(result.columns))


def _correction_key(
    *,
    datatable_id: uuid.UUID,
    parent_transaction_id: uuid.UUID | None,
    source_match: dict[str, Any],
    expected_current_identity: dict[str, Any],
    corrected_identity: dict[str, Any],
    reason: str,
) -> str:
    payload = json.dumps(
        {
            "datatable_id": str(datatable_id),
            "parent_transaction_id": (
                str(parent_transaction_id) if parent_transaction_id is not None else None
            ),
            "source_match": source_match,
            "expected_current_identity": expected_current_identity,
            "corrected_identity": corrected_identity,
            "reason": reason,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return f"observation-correction:{hashlib.sha256(payload.encode()).hexdigest()}"


__all__ = ["ObservationIdentityCorrection", "correct_observation_identity"]
