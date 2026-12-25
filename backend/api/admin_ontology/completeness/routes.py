"""Route handler for the admin ontology completeness endpoint."""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlmodel import col, select

from backend.api.admin_ontology.completeness.queries import (
    _latest_profiles,
    _latest_projection_runs,
    _latest_runs,
    _pipeline_cursors,
    _project_tenant_filter,
)
from backend.api.admin_ontology.completeness.schemas import (
    OntologyCompletenessAssetRow,
    OntologyCompletenessMappingRow,
    OntologyCompletenessPolicy,
    OntologyCompletenessQueueHealth,
    OntologyCompletenessResponse,
    OntologyCompletenessSummary,
)
from backend.api.admin_ontology.completeness.status import (
    _contract_metadata,
    _contract_policy,
    _contract_status,
    _mapping_status,
    _profile_status,
    _projection_metadata_int,
    _projection_profile_completed,
    _projection_status,
    _rollup_status,
)
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.documents.documents import Document
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.assets.workspace_enrichment import load_note_map, load_tag_map
from backend.modules.ontology.asset_contracts.batch_context import OntologyContractBatchContext
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
from backend.modules.ontology.document_execution_queue import (
    document_entity_execution_queue_health,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint

router = APIRouter()


def _stamped_contributions(run: OntologyProjectionRun | None) -> tuple[int, int]:
    """Entity and relationship contribution counts the run stamped, or zeros.

    Counting contribution or evidence rows per source asset at request time
    scans millions of rows (the evidence view expands bundles); the stamps
    are what the run itself recorded and cost nothing to read. A run that
    never stamped (failed before finishing) reports zero.
    """

    if run is None:
        return 0, 0
    return int(run.entity_contribution_count or 0), int(run.relationship_contribution_count or 0)


@router.get("", response_model=OntologyCompletenessResponse)
def get_ontology_completeness(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> OntologyCompletenessResponse:
    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="ontology.build.read"
        )
        project = verify_project_access(session, project_id, user)
        # Rows carry asset names, tags, and note text: all asset metadata,
        # so the project's metadata export controls apply as they do on the
        # tag and note endpoints.
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        table_stmt = (
            select(DataTable)
            .where(DataTable.project_id == project.id)
            .where(col(DataTable.archived_at).is_(None))
            .order_by(col(DataTable.display_name).asc())
        )
        tables = session.scalars(
            _project_tenant_filter(table_stmt, DataTable, project.tenant_id)
        ).all()
        document_stmt = (
            select(Document)
            .where(Document.project_id == project.id)
            .where(col(Document.archived_at).is_(None))
            .where(col(Document.deleted_at).is_(None))
            .order_by(col(Document.title).asc())
        )
        documents = session.scalars(
            _project_tenant_filter(document_stmt, Document, project.tenant_id)
        ).all()
        table_ids = [table.id for table in tables]
        mappings: list[TabularOntologyMapping] = []
        if table_ids:
            mapping_stmt = (
                select(TabularOntologyMapping)
                .where(TabularOntologyMapping.project_id == project.id)
                .where(TabularOntologyMapping.status == "active")
                .where(col(TabularOntologyMapping.datatable_id).in_(table_ids))
                .order_by(col(TabularOntologyMapping.version).desc())
            )
            mappings = list(
                session.scalars(
                    _project_tenant_filter(mapping_stmt, TabularOntologyMapping, project.tenant_id)
                ).all()
            )
        mappings_by_table: dict[uuid.UUID, list[TabularOntologyMapping]] = defaultdict(list)
        for mapping in mappings:
            mappings_by_table[mapping.datatable_id].append(mapping)

        batch_context = OntologyContractBatchContext.load(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            documents=documents,
            datatables=tables,
            active_mappings=mappings,
        )
        latest_profiles = _latest_profiles(session, table_ids=table_ids)
        mapping_ids = [mapping.id for mapping in mappings]
        latest_run_by_mapping, latest_success_by_mapping = _latest_runs(
            session, mapping_ids=mapping_ids
        )
        pipeline_cursors = _pipeline_cursors(
            session, project_id=project.id, mapping_ids=mapping_ids
        )
        asset_refs = [
            *[(AssetKind.DATATABLE.value, table.id) for table in tables],
            *[(AssetKind.DOCUMENT.value, document.id) for document in documents],
        ]
        latest_projection_by_asset = _latest_projection_runs(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            asset_refs=asset_refs,
        )
        tags_by_asset = load_tag_map(session, project.id, asset_refs)
        notes_by_asset = load_note_map(session, project.id, asset_refs)

        assets: list[OntologyCompletenessAssetRow] = []
        status_counts: Counter[str] = Counter()
        for table in tables:
            asset_key = (AssetKind.DATATABLE.value, table.id)
            latest_projection = latest_projection_by_asset.get(asset_key)
            stamped_entities, stamped_relationships = _stamped_contributions(latest_projection)
            current_schema = schema_fingerprint(table)
            contract = compile_ontology_contract(
                session,
                project_id=project.id,
                source_asset_kind=AssetKind.DATATABLE,
                source_asset_id=table.id,
                target_asset_key="tabular_ontology",
                batch_context=batch_context,
            )
            contract_fields = _contract_metadata(contract)
            contract_policy = _contract_policy(
                batch_context.policy_row(
                    source_asset_kind=AssetKind.DATATABLE.value,
                    source_asset_id=table.id,
                    target_asset_key="tabular_ontology",
                ),
                source_asset_kind=AssetKind.DATATABLE,
            )
            contract_status_value, contract_reason = _contract_status(
                contract=contract,
                latest_projection=latest_projection,
            )
            profile = latest_profiles.get(table.id)
            mapping_rows: list[OntologyCompletenessMappingRow] = []
            for mapping in mappings_by_table.get(table.id, []):
                latest_run = latest_run_by_mapping.get(mapping.id)
                latest_success = latest_success_by_mapping.get(mapping.id)
                status_value, reason = _mapping_status(
                    table=table,
                    mapping=mapping,
                    current_schema=current_schema,
                    latest_run=latest_run,
                    latest_success=latest_success,
                    pipeline_cursor_transaction_id=pipeline_cursors.get((mapping.id, table.id)),
                )
                metric_run = latest_success or latest_run
                mapping_rows.append(
                    OntologyCompletenessMappingRow(
                        mapping_id=mapping.id,
                        name=mapping.name,
                        version=mapping.version,
                        status=status_value,
                        reason=reason,
                        latest_run_id=latest_run.id if latest_run else None,
                        latest_run_status=latest_run.status if latest_run else None,
                        latest_error=(
                            latest_run.error if status_value == "failed" and latest_run else None
                        ),
                        latest_run_started_at=latest_run.started_at if latest_run else None,
                        latest_run_completed_at=latest_run.completed_at if latest_run else None,
                        latest_success_run_id=latest_success.id if latest_success else None,
                        latest_success_status=latest_success.status if latest_success else None,
                        latest_success_completed_at=(
                            latest_success.completed_at if latest_success else None
                        ),
                        entity_count=metric_run.entity_count if metric_run else 0,
                        relationship_count=metric_run.relationship_count if metric_run else 0,
                        failed_row_count=metric_run.failed_row_count if metric_run else 0,
                    )
                )

            if mapping_rows:
                # Tabular assets are defined by their mapping contracts:
                # once a mapping exists, its materialization status IS the
                # asset's status. The document-extraction contract (chunking,
                # entity_projection_config, ...) must never override it -
                # that rubric belongs to the extraction path this table is
                # not on, and overriding here painted mapped tables as
                # "blocked"/"contract incomplete".
                status_value, reason = _rollup_status(mapping_rows)
            elif contract_status_value in (None, "disabled"):
                # No mapping but the extraction path is deliberately in
                # play: the contract is fully configured (no blockers ->
                # row-agent policy opted in) or explicitly disabled. A mere
                # blocked auto-dispatched projection attempt does NOT count
                # as opting in - those exist for every table and kept
                # unmapped tables painted "blocked" under a rubric they
                # never chose.
                status_value, reason = _projection_status(
                    asset_label="DataTable",
                    updated_at=table.updated_at,
                    live_transaction_id=table.live_transaction_id,
                    latest_projection=latest_projection,
                )
                if contract_status_value is not None:
                    status_value, reason = contract_status_value, contract_reason or reason
            else:
                # Neither path is configured (no mapping, no projection, and
                # the extraction contract still has blockers). For a table
                # the natural next step is a mapping, not an extraction
                # contract - say so instead of scolding about missing
                # extraction components.
                status_value = "missing_mapping"
                # A specific contract diagnosis (broken row-agent opt-in,
                # source-unreadable deactivation) beats the generic
                # author-a-mapping nudge.
                reason = contract_reason or (
                    "No tabular ontology mapping - profile the table and author "
                    "a mapping contract (or configure row-agent extraction)."
                )
            status_counts[status_value] += 1
            latest_successes = [
                row for row in mapping_rows if row.latest_success_completed_at is not None
            ]
            latest_success_row = max(
                latest_successes,
                key=lambda row: row.latest_success_completed_at or datetime.min,
                default=None,
            )
            projection_entity_count = _projection_metadata_int(latest_projection, "entity_count")
            projection_relationship_count = _projection_metadata_int(
                latest_projection,
                "inferred_relationship_auto_accepted",
            )
            projection_failed_count = _projection_metadata_int(
                latest_projection,
                "failed_batch_count",
            )
            assets.append(
                OntologyCompletenessAssetRow(
                    asset_id=table.id,
                    asset_kind="datatable",
                    name=table.display_name,
                    row_count=table.row_count,
                    updated_at=table.updated_at,
                    live_transaction_id=table.live_transaction_id,
                    schema_fingerprint=current_schema,
                    status=status_value,
                    reason=reason,
                    **contract_fields,
                    contract_policy=contract_policy,
                    mapping_count=len(mapping_rows),
                    profile_status=_profile_status(
                        table,
                        profile,
                        current_schema=current_schema,
                        latest_projection=latest_projection,
                    ),
                    latest_profile_at=(
                        profile.captured_at
                        if profile
                        else (
                            latest_projection.completed_at
                            if latest_projection is not None
                            and _projection_profile_completed(latest_projection)
                            else None
                        )
                    ),
                    latest_profile_transaction_id=(
                        profile.source_transaction_id
                        if profile
                        else (
                            table.live_transaction_id
                            if latest_projection is not None
                            and _projection_profile_completed(latest_projection)
                            else None
                        )
                    ),
                    latest_materialized_at=(
                        latest_success_row.latest_success_completed_at
                        if latest_success_row
                        else (latest_projection.completed_at if latest_projection else None)
                    ),
                    latest_materialization_status=(
                        latest_success_row.latest_success_status
                        if latest_success_row
                        else (latest_projection.status if latest_projection else None)
                    ),
                    entity_count=sum(row.entity_count for row in mapping_rows)
                    or stamped_entities
                    or projection_entity_count,
                    relationship_count=sum(row.relationship_count for row in mapping_rows)
                    or stamped_relationships
                    or projection_relationship_count,
                    failed_row_count=sum(row.failed_row_count for row in mapping_rows)
                    or projection_failed_count,
                    mappings=mapping_rows,
                    tags=tags_by_asset.get(asset_key, []),
                    note=notes_by_asset.get(asset_key),
                )
            )

        for document in documents:
            asset_key = (AssetKind.DOCUMENT.value, document.id)
            contract = compile_ontology_contract(
                session,
                project_id=project.id,
                source_asset_kind=AssetKind.DOCUMENT,
                source_asset_id=document.id,
                target_asset_key="entities",
                batch_context=batch_context,
            )
            latest_projection = latest_projection_by_asset.get(asset_key)
            stamped_entities, stamped_relationships = _stamped_contributions(latest_projection)
            contract_fields = _contract_metadata(contract)
            contract_policy = _contract_policy(
                batch_context.policy_row(
                    source_asset_kind=AssetKind.DOCUMENT.value,
                    source_asset_id=document.id,
                    target_asset_key="entities",
                ),
                source_asset_kind=AssetKind.DOCUMENT,
            )
            maybe_status, maybe_reason = _contract_status(
                contract=contract,
                latest_projection=latest_projection,
            )
            if maybe_status is None:
                status_value, reason = _projection_status(
                    asset_label="Document",
                    updated_at=document.updated_at,
                    live_transaction_id=None,
                    latest_projection=latest_projection,
                )
            else:
                status_value = maybe_status
                reason = maybe_reason or ""
            status_counts[status_value] += 1
            assets.append(
                OntologyCompletenessAssetRow(
                    asset_id=document.id,
                    asset_kind="document",
                    name=document.title,
                    row_count=document.chunk_count,
                    updated_at=document.updated_at,
                    live_transaction_id=None,
                    schema_fingerprint="",
                    status=status_value,
                    reason=reason or "",
                    **contract_fields,
                    contract_policy=contract_policy,
                    mapping_count=0,
                    profile_status="unknown",
                    latest_profile_at=None,
                    latest_profile_transaction_id=None,
                    latest_materialized_at=latest_projection.completed_at
                    if latest_projection is not None
                    else None,
                    latest_materialization_status=latest_projection.status
                    if latest_projection is not None
                    else None,
                    entity_count=stamped_entities,
                    relationship_count=stamped_relationships,
                    failed_row_count=0,
                    mappings=[],
                    tags=tags_by_asset.get(asset_key, []),
                    note=notes_by_asset.get(asset_key),
                )
            )

        summary = OntologyCompletenessSummary(
            total_assets=len(assets),
            mapped_assets=sum(
                1
                for row in assets
                if row.mapping_count > 0
                or (
                    "entity_projection_config" in row.required_components
                    and "entity_projection_config" not in row.missing_contract_items
                )
            ),
            disabled_assets=status_counts["disabled"],
            contract_incomplete_assets=status_counts["contract_incomplete"],
            blocked_assets=status_counts["blocked"],
            needs_review_assets=status_counts["needs_review"],
            missing_mapping_assets=status_counts["missing_mapping"],
            never_materialized_assets=status_counts["never_materialized"],
            running_assets=status_counts["running"],
            failed_assets=status_counts["failed"],
            stale_assets=status_counts["stale"],
            partial_assets=status_counts["partial"],
            up_to_date_assets=status_counts["up_to_date"],
        )
        return OntologyCompletenessResponse(
            project_id=project.id,
            policy=OntologyCompletenessPolicy(
                scope=(
                    "Active DataTables; freshness is evaluated for active tabular "
                    "ontology mappings."
                ),
                tabular_trigger=(
                    "datatable.materialized dispatches configured tabular mappings "
                    "or row-agent projections."
                ),
                document_trigger=(
                    "document.chunks.materialized dispatches document.vectors and entities; "
                    "workspace-only vector chunks are not ontology sources."
                ),
                freshness_basis=(
                    "A configured DataTable is up-to-date when its latest successful ontology "
                    "projection consumed the live transaction and current schema."
                ),
            ),
            summary=summary,
            assets=assets,
            document_entity_queue=OntologyCompletenessQueueHealth(
                **document_entity_execution_queue_health(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                )
            ),
        )
