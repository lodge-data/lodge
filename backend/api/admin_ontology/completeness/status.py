"""Status helpers for the admin ontology completeness endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from backend.api.admin_ontology.completeness.queries import _normalise
from backend.api.admin_ontology.completeness.schemas import (
    OntologyCompletenessContractPolicy,
    OntologyCompletenessMappingRow,
    OntologyCoverageStatus,
    OntologyProfileStatus,
)
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
    TabularOntologyProfile,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_DISABLED,
    OntologyAssetContract,
)
from backend.modules.ontology.asset_contracts.types import (
    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS,
    TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY,
)
from backend.modules.ontology.asset_contracts.utils import (
    _contract_allowed_types_from_policy_row,
)

_SUCCESS_STATUSES = {"completed", "completed_with_errors"}


def _contract_metadata(contract: OntologyAssetContract) -> dict[str, Any]:
    blockers = list(contract.blocking_errors)
    required = [component.key for component in contract.components if component.required]
    disabled = [
        component.key for component in contract.components if component.status == "disabled"
    ]
    missing = [
        component.key
        for component in contract.components
        if component.required
        and component.status in {"missing", "stale", "blocked", "needs_review"}
    ]
    relationship_projectors = [
        *contract.relationship_projectors,
        *[
            f"inferred_relationship_type:{type_id}"
            for type_id in contract.inferred_relationship_type_ids
        ],
    ]
    return {
        "contract_mode": contract.mode,
        "contract_status": contract.status,
        "contract_reason": blockers[0] if blockers else "Ontology contract is complete.",
        "missing_contract_items": missing,
        "required_components": required,
        "disabled_components": disabled,
        "entity_types": list(contract.emitted_entity_types),
        "resolution_modes": {
            entity_type: resolution_contract.strategy
            for entity_type, resolution_contract in (contract.resolution_contracts or {}).items()
        },
        "relationship_projectors": relationship_projectors,
    }


def _contract_policy(
    row: OntologyProjectionPolicy | None,
    *,
    source_asset_kind: AssetKind,
) -> OntologyCompletenessContractPolicy:
    if row is None:
        # Without a policy row a DataTable projects whatever its active mappings
        # emit, unrestricted by type; a document has no extraction scope yet.
        default_scope: Literal["selected", "unbounded"] = (
            "unbounded" if source_asset_kind == AssetKind.DATATABLE else "selected"
        )
        return OntologyCompletenessContractPolicy(
            policy_id=None,
            inherited=False,
            entity_type_scope=default_scope,
            relationship_type_scope=default_scope,
            allowed_entity_types=[],
            allowed_relationship_types=[],
            tabular_entity_projection_mode="mapping",
        )
    metadata = row.metadata_json if isinstance(row.metadata_json, dict) else {}
    allowed_entity_types, allowed_relationship_types = _contract_allowed_types_from_policy_row(row)
    return OntologyCompletenessContractPolicy(
        policy_id=row.id,
        inherited=row.source_asset_id is None,
        entity_type_scope=(
            "unbounded" if metadata.get("entity_type_scope") == "unbounded" else "selected"
        ),
        relationship_type_scope=(
            "unbounded" if metadata.get("relationship_type_scope") == "unbounded" else "selected"
        ),
        allowed_entity_types=list(allowed_entity_types),
        allowed_relationship_types=list(allowed_relationship_types),
        tabular_entity_projection_mode=(
            "agent_rows"
            if metadata.get(TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY)
            == TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
            else "mapping"
        ),
    )


def _contract_status(
    *,
    contract: OntologyAssetContract,
    latest_projection: OntologyProjectionRun | None,
) -> tuple[OntologyCoverageStatus | None, str | None]:
    if contract.mode == CONTRACT_MODE_DISABLED:
        return "disabled", "Ontology is disabled for this asset."
    if contract.blocking_errors:
        if latest_projection is not None and latest_projection.status == "blocked":
            return "blocked", contract.blocking_errors[0]
        return "contract_incomplete", contract.blocking_errors[0]
    return None, None


def _projection_needs_review(projection: OntologyProjectionRun) -> bool:
    if str(projection.status) == "needs_review":
        return True
    for stage in (projection.stage_statuses or {}).values():
        if not isinstance(stage, dict):
            continue
        if stage.get("status") == "needs_review":
            return True
        details = stage.get("details")
        if isinstance(details, dict):
            try:
                if int(details.get("needs_review") or 0) > 0:
                    return True
            except (TypeError, ValueError):
                continue
    return False


def _projection_status(
    *,
    asset_label: str,
    updated_at: datetime | None,
    live_transaction_id: uuid.UUID | None,
    latest_projection: OntologyProjectionRun | None,
) -> tuple[OntologyCoverageStatus, str]:
    if latest_projection is None:
        return (
            "never_materialized",
            f"Ontology contract is ready, but no {asset_label} ontology projection has run yet.",
        )
    if latest_projection.status == "running":
        return "running", f"{asset_label} ontology projection is currently running."
    if latest_projection.status == "blocked":
        if _projection_needs_review(latest_projection):
            return (
                "needs_review",
                latest_projection.failure_summary
                or "Entity resolution decisions need review before ontology can finish.",
            )
        return (
            "blocked",
            latest_projection.failure_summary or "Ontology projection is blocked.",
        )
    if latest_projection.status == "failed":
        return (
            "failed",
            latest_projection.failure_summary or "Latest ontology projection failed.",
        )
    metadata = latest_projection.metadata_json or {}
    if live_transaction_id is not None and metadata.get("source_transaction_id"):
        if str(metadata.get("source_transaction_id")) != str(live_transaction_id):
            return "stale", "Latest ontology projection did not consume the live transaction."
        if latest_projection.status == "completed_with_errors":
            return "partial", "Latest ontology projection completed with errors."
        return "up_to_date", f"Latest ontology projection consumed the current {asset_label}."
    completed_at = _normalise(latest_projection.completed_at)
    normalised_updated_at = _normalise(updated_at)
    if completed_at is not None and normalised_updated_at is not None:
        if completed_at < normalised_updated_at:
            return "stale", f"{asset_label} changed after the latest ontology projection."
    if latest_projection.status == "completed_with_errors":
        return "partial", "Latest ontology projection completed with errors."
    return "up_to_date", f"Latest ontology projection consumed the current {asset_label}."


def _projection_metadata_int(
    projection: OntologyProjectionRun | None,
    key: str,
) -> int:
    if projection is None:
        return 0
    try:
        return int((projection.metadata_json or {}).get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _projection_profile_completed(projection: OntologyProjectionRun | None) -> bool:
    if projection is None or projection.status not in _SUCCESS_STATUSES:
        return False
    stage = (projection.stage_statuses or {}).get("profile_consolidation")
    return isinstance(stage, dict) and stage.get("status") == "completed"


def _profile_status(
    table: DataTable,
    profile: TabularOntologyProfile | None,
    *,
    current_schema: str,
    latest_projection: OntologyProjectionRun | None = None,
) -> OntologyProfileStatus:
    if profile is None:
        if latest_projection is not None and _projection_profile_completed(latest_projection):
            metadata = latest_projection.metadata_json or {}
            source_transaction_id = metadata.get("source_transaction_id")
            if table.live_transaction_id is not None:
                if source_transaction_id is None:
                    return "unknown"
                return (
                    "current"
                    if str(source_transaction_id) == str(table.live_transaction_id)
                    else "stale"
                )
            completed_at = _normalise(latest_projection.completed_at)
            updated_at = _normalise(table.updated_at)
            if completed_at is not None and updated_at is not None and completed_at < updated_at:
                return "stale"
            return "current"
        return "missing"
    if profile.schema_fingerprint != current_schema:
        return "stale"
    if table.live_transaction_id is not None:
        if profile.source_transaction_id is None:
            return "unknown"
        return "current" if profile.source_transaction_id == table.live_transaction_id else "stale"
    captured_at = _normalise(profile.captured_at)
    updated_at = _normalise(table.updated_at)
    if captured_at is not None and updated_at is not None and captured_at < updated_at:
        return "stale"
    return "current"


def _freshness_reason(
    *,
    table: DataTable,
    mapping: TabularOntologyMapping,
    latest_success: TabularOntologyMaterializationRun,
    current_schema: str,
    pipeline_cursor_transaction_id: uuid.UUID | None = None,
) -> str | None:
    if mapping.schema_fingerprint != current_schema:
        return "Active mapping was approved against an older table schema."
    completed_at = _normalise(latest_success.completed_at)
    approved_at = _normalise(mapping.approved_at)
    if completed_at is not None and approved_at is not None and completed_at < approved_at:
        return "Mapping was approved after the latest successful materialization."
    if latest_success.schema_fingerprint != current_schema:
        return "Latest materialization used an older table schema."
    from backend.modules.ontology.timeseries.cache_completion import cache_completion_current

    if not cache_completion_current(mapping, latest_success):
        return "Time-series fast reads have not been verified for this materialization."
    if table.live_transaction_id is not None:
        if latest_success.source_transaction_id is None:
            return "Latest materialization predates transaction-aware freshness tracking."
        if (
            latest_success.source_transaction_id != table.live_transaction_id
            # A live pipeline's mapping step read every window up to the live
            # snapshot itself; only this check can be met that way.
            and pipeline_cursor_transaction_id != table.live_transaction_id
        ):
            return "Latest materialization did not consume the table's live transaction."
        return None
    updated_at = _normalise(table.updated_at)
    if completed_at is not None and updated_at is not None and completed_at < updated_at:
        return "Table metadata changed after the latest materialization."
    return None


def _mapping_status(
    *,
    table: DataTable,
    mapping: TabularOntologyMapping,
    current_schema: str,
    latest_run: TabularOntologyMaterializationRun | None,
    latest_success: TabularOntologyMaterializationRun | None,
    pipeline_cursor_transaction_id: uuid.UUID | None = None,
) -> tuple[OntologyCoverageStatus, str]:
    """``pipeline_cursor_transaction_id`` is where a live pipeline's "map into
    ontology" step has read this table up to. That step applies each window's
    new rows itself without a full materialization, so a cursor at the live
    transaction means the mapping holds the table's live data."""
    if latest_run is not None and latest_run.status == "running":
        return "running", "Ontology materialization is currently running."
    if latest_success is None:
        if latest_run is not None and latest_run.status == "failed":
            return "failed", "Latest ontology materialization failed before any success."
        return "never_materialized", "Active mapping exists but has never materialized."
    if latest_run is not None and latest_run.status == "failed":
        latest_run_started = _normalise(latest_run.started_at)
        latest_success_completed = _normalise(latest_success.completed_at)
        if latest_success_completed is None or (
            latest_run_started is not None and latest_run_started > latest_success_completed
        ):
            return "failed", "Latest ontology materialization failed."
    stale_reason = _freshness_reason(
        table=table,
        mapping=mapping,
        latest_success=latest_success,
        current_schema=current_schema,
        pipeline_cursor_transaction_id=pipeline_cursor_transaction_id,
    )
    if stale_reason is not None:
        return "stale", stale_reason
    if latest_success.status == "completed_with_errors":
        return "partial", "Latest materialization completed with row-level errors."
    if (
        table.live_transaction_id is not None
        and latest_success.source_transaction_id != table.live_transaction_id
    ):
        return "up_to_date", "The pipeline applied every row up to the table's live data."
    return "up_to_date", "Latest materialization consumed the table's live data."


def _rollup_status(
    mapping_rows: list[OntologyCompletenessMappingRow],
) -> tuple[OntologyCoverageStatus, str]:
    if not mapping_rows:
        return "missing_mapping", "No active tabular ontology mapping."
    precedence: list[OntologyCoverageStatus] = [
        "running",
        "failed",
        "stale",
        "never_materialized",
        "partial",
        "up_to_date",
    ]
    statuses = {row.status for row in mapping_rows}
    for status in precedence:
        if status in statuses:
            matching = next(row for row in mapping_rows if row.status == status)
            return status, matching.reason
    return "missing_mapping", "No active tabular ontology mapping."
