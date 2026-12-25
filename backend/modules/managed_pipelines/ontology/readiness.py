"""Durable mapping completion evidence for pipeline DataTable outputs."""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.tables.transactions.ancestry import (
    ChangeEvidenceUnavailable,
    transaction_ancestry,
)
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.managed_pipelines.ontology.policy_fingerprint import policy_fingerprint
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_baseline import (
    semantic_materialization_options,
)
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    MaterializationRefreshPaused,
    request_run_cancellation,
)
from backend.modules.ontology.projection.materialization_semantics import (
    stamp_relationship_semantics,
)
from backend.modules.ontology.projection.policy_runner import CONTEXT_TRIGGER_KIND
from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
    repin_compatible_mappings,
)

READINESS_ROLE = "pipeline_ontology_readiness"


def mapping_request(
    session: Session,
    *,
    run: ManagedPipelineRun,
    table: DataTable,
    mapping: TabularOntologyMapping,
    node_key: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Freeze the source and semantic request before admitting a child worker."""
    if (
        table.tenant_id != run.tenant_id
        or table.project_id != run.project_id
        or mapping.tenant_id != run.tenant_id
        or mapping.project_id != run.project_id
        or mapping.datatable_id != table.id
    ):
        raise ManagedPipelineValidationError("Ontology mapping is outside pipeline source scope")
    if table.live_transaction_id is None:
        raise ManagedPipelineValidationError(
            "Ontology readiness requires a committed source snapshot"
        )
    context = {
        **metadata,
        CONTEXT_TRIGGER_KIND: "pipeline",
        "pipeline_ontology_mapping_fingerprint": hashlib.sha256(
            json.dumps(
                {
                    "version": mapping.version,
                    "updated_at": mapping.updated_at.isoformat(),
                    "config": mapping.mapping_config,
                    "schema_fingerprint": mapping.schema_fingerprint,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest(),
        "producer_kind": "managed_pipeline",
        "managed_pipeline_run_id": str(run.id),
        "managed_pipeline_node_key": node_key,
    }
    options = stamp_relationship_semantics(
        {
            "include_inferred_relationships": False,
            "trigger_kind": "pipeline",
            "materialization_context": context,
            "relationship_dependency_fingerprint": relationship_dependency_fingerprint(
                session, mapping=mapping
            ),
        },
        mapping,
    )
    return {
        "role": READINESS_ROLE,
        "asset_kind": "tabular_ontology_materialization_run",
        "node_key": node_key,
        "source_asset_id": str(table.id),
        "mapping_id": str(mapping.id),
        "source_transaction_id": _id(table.live_transaction_id),
        "mapping_version": mapping.version,
        "mapping_updated_at": mapping.updated_at.isoformat(),
        "mapping_config": copy.deepcopy(mapping.mapping_config),
        "schema_fingerprint": mapping.schema_fingerprint,
        "mapping_branch_id": _id(mapping.project_branch_id),
        "table_branch_id": _id(table.project_branch_id),
        "requested_options": options,
        "status": "pending",
    }


def advance_mapping_request(
    session: Session,
    *,
    run: ManagedPipelineRun,
    evidence: dict[str, Any],
    current_policy_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Reconcile immutable child IDs; a queued asset dispatch is never proof."""
    if evidence.get("asset_kind") == "ontology_projection_run":
        from .row_agent_readiness import advance_row_agent_request

        return advance_row_agent_request(session, run=run, evidence=evidence)
    result = copy.deepcopy(evidence)
    if result.get("status") in {"completed", "failed", "cancelled"}:
        return result
    expected_policy = result["requested_options"]["materialization_context"].get(
        "pipeline_ontology_policy_fingerprint"
    )
    if expected_policy is not None and expected_policy != current_policy_fingerprint:
        return _failed(result, "Ontology policy changed during the pipeline; start a new run")
    table = session.get(DataTable, uuid.UUID(result["source_asset_id"]))
    mapping = session.get(TabularOntologyMapping, uuid.UUID(result["mapping_id"]))
    if (
        table is None
        or mapping is None
        or table.tenant_id != run.tenant_id
        or table.project_id != run.project_id
        or mapping.tenant_id != run.tenant_id
        or mapping.project_id != run.project_id
        or mapping.datatable_id != table.id
        or _id(table.project_branch_id) != result["table_branch_id"]
        or _id(mapping.project_branch_id) != result["mapping_branch_id"]
    ):
        return _failed(result, "Ontology source or mapping is missing or outside pipeline scope")
    # The source may move past the frozen commit while the pipeline waits: a
    # compaction lands seconds after every fragmenting sync, and a later sync
    # only adds newer data. Work on any commit built on the frozen one proves
    # this output; a commit on another line of history does not.
    if (
        table.archived_at is not None
        or mapping.status != "active"
        or not _builds_on_frozen_source(session, table, table.live_transaction_id, result)
        or mapping.schema_fingerprint != result["schema_fingerprint"]
        or mapping.version != result["mapping_version"]
        or mapping.updated_at.isoformat() != result["mapping_updated_at"]
        or mapping.mapping_config != result["mapping_config"]
    ):
        return _failed(result, "Ontology inputs changed during the pipeline; start a new run")
    # Target mappings materialize on their own schedule, and often in an
    # earlier step of this same pipeline. Follow their current generation: a
    # child certifies the request only when it ran against that generation
    # (a claim re-stamps the dependencies it actually reads).
    result["requested_options"]["relationship_dependency_fingerprint"] = (
        relationship_dependency_fingerprint(session, mapping=mapping)
    )
    child = (
        session.get(TabularOntologyMaterializationRun, uuid.UUID(result["asset_id"]))
        if result.get("asset_id")
        else None
    )
    if result.get("asset_id") and child is None:
        return _failed(result, "Ontology materialization run disappeared")
    if child is not None and not _child_scope(child, run, mapping):
        return _failed(result, "Ontology materialization is outside pipeline scope")
    matches = child is not None and _matches(session, table, child, result)
    if child is None or (not matches and child.status not in MATERIALIZATION_RUN_STATUSES.active):
        try:
            child = enqueue_materialization_run(
                session,
                mapping=mapping,
                datatable=table,
                tenant_id=run.tenant_id,
                actor_id=run.actor_id,
                trigger_kind="pipeline",
                materialization_context=result["requested_options"]["materialization_context"],
            )
        except MaterializationRefreshPaused as exc:
            # An operator pause, or a hold only an edit clears, fails this step
            # with its reason instead of raising out of the pipeline tick.
            return _failed(result, str(exc))
        session.flush()
        result["asset_id"] = str(child.id)
        matches = _matches(session, table, child, result)
    if not matches:
        result.update(status="running", reason="Waiting for earlier ontology work to finish")
    elif child.status == "completed" and not child.failed_row_count:
        result.update(
            status="completed",
            completed_at=child.completed_at.isoformat() if child.completed_at else None,
        )
        if child.completed_at is None:
            return _failed(result, "Ontology materialization has no completion evidence")
    elif child.status in MATERIALIZATION_RUN_STATUSES.active:
        result.update(
            status="running",
            stage=child.stage,
            rows_processed=child.row_count,
            reason="Waiting for ontology materialization",
        )
    else:
        result.update(
            status="cancelled" if child.status == "cancelled" else "failed",
            reason=child.error or f"Ontology materialization ended as {child.status}",
        )
    return result


_PIPELINE_STOPPED_REASON = (
    "cancelled before it started: the pipeline run that asked for it stopped; "
    "the next run of the pipeline or the mapping materializes it"
)


def cancel_owned_requests(
    session: Session, *, run: ManagedPipelineRun, assets: list[dict[str, Any]]
) -> None:
    """Leave shared child work intact when a pipeline stops waiting for it."""
    for item in sorted(assets, key=lambda value: str(value.get("asset_id") or "")):
        if (
            item.get("role") == READINESS_ROLE
            and item.get("asset_kind") == "ontology_projection_run"
        ):
            from .row_agent_readiness import cancel_row_agent_request

            cancel_row_agent_request(session, run=run, evidence=item)
            continue
        if item.get("role") != READINESS_ROLE or not item.get("asset_id"):
            continue
        child = session.get(TabularOntologyMaterializationRun, uuid.UUID(item["asset_id"]))
        if (
            child is None
            or child.tenant_id != run.tenant_id
            or child.project_id != run.project_id
            or str(child.mapping_id) != item.get("mapping_id")
            or str(child.datatable_id) != item.get("source_asset_id")
            or _id(child.project_branch_id) != item.get("mapping_branch_id")
        ):
            continue
        context = (child.execution_options or {}).get("materialization_context") or {}
        if context.get("managed_pipeline_run_id") != str(run.id) or context.get(
            "managed_pipeline_node_key"
        ) != item.get("node_key"):
            continue
        # Serialize against enqueue's active-run lock before checking whether
        # another pipeline committed a shared waiter for this child.
        session.refresh(child, with_for_update={"key_share": True})
        context = (child.execution_options or {}).get("materialization_context") or {}
        if context.get("managed_pipeline_run_id") == str(run.id) and context.get(
            "managed_pipeline_node_key"
        ) == item.get("node_key"):
            if not _shared_waiter(session, run, str(child.id)):
                request_run_cancellation(session, run=child, reason=_PIPELINE_STOPPED_REASON)


def _shared_waiter(
    session: Session, owner: ManagedPipelineRun, child_id: str, *, field: str = "asset_id"
) -> bool:
    reference = [{"role": READINESS_ROLE, field: child_id}]
    runs = select(ManagedPipelineRun.id).where(
        ManagedPipelineRun.tenant_id == owner.tenant_id,
        ManagedPipelineRun.project_id == owner.project_id,
        ManagedPipelineRun.id != owner.id,
        col(ManagedPipelineRun.status).in_(["pending", "running"]),
    )
    if session.exec(
        runs.where(col(ManagedPipelineRun.output_assets).contains(reference)).limit(1)
    ).first():
        return True
    return (
        session.exec(
            runs.join(
                ManagedPipelineRunNode,
                col(ManagedPipelineRunNode.run_id) == col(ManagedPipelineRun.id),
            )
            .where(
                col(ManagedPipelineRunNode.output_assets).contains(reference),
                col(ManagedPipelineRunNode.status).in_(["pending", "running"]),
            )
            .limit(1)
        ).first()
        is not None
    )


def _builds_on_frozen_source(
    session: Session,
    table: DataTable,
    transaction_id: uuid.UUID | None,
    evidence: dict[str, Any],
) -> bool:
    """Whether ``transaction_id`` is the frozen source commit or a later one on top of it.

    Later commits include compactions, which rewrite files without changing
    rows, and later syncs. Work on either reflects the table at or after the
    frozen commit; a commit on another line of history does not.
    """
    frozen = uuid.UUID(evidence["source_transaction_id"])
    if transaction_id is None:
        return False
    if transaction_id == frozen:
        return True
    try:
        return transaction_ancestry(session, table, transaction_id, stop=frozen)[-1] == frozen
    except ChangeEvidenceUnavailable:
        return False


def _matches(
    session: Session,
    table: DataTable,
    child: TabularOntologyMaterializationRun,
    evidence: dict[str, Any],
) -> bool:
    return (
        _builds_on_frozen_source(session, table, child.source_transaction_id, evidence)
        and child.schema_fingerprint == evidence["schema_fingerprint"]
        and semantic_materialization_options(child.execution_options)
        == semantic_materialization_options(evidence["requested_options"])
    )


def _child_scope(
    child: TabularOntologyMaterializationRun,
    run: ManagedPipelineRun,
    mapping: TabularOntologyMapping,
) -> bool:
    return (
        child.tenant_id == run.tenant_id
        and child.project_id == run.project_id
        and child.mapping_id == mapping.id
        and child.datatable_id == mapping.datatable_id
        and child.project_branch_id == mapping.project_branch_id
    )


def _id(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def _failed(value: dict[str, Any], reason: str) -> dict[str, Any]:
    value.update(status="failed", reason=reason)
    return value


def prepare_table_requests(
    session: Session,
    *,
    run: ManagedPipelineRun,
    table: DataTable,
    node_key: str,
) -> list[dict[str, Any]]:
    """Select approved mapping work using the ordinary projection policy."""
    from backend.modules.assets import AssetKind
    from backend.modules.events.bus import build_domain_event
    from backend.modules.lineage.materialization_contract import build_materialization_event_payload
    from backend.modules.ontology.asset_contracts.service import (
        CONTRACT_MODE_DISABLED,
        compile_ontology_contract,
    )
    from backend.modules.ontology.projection.policy_runner import (
        projection_requests_for_datatable_event,
        resolve_projection_policy,
    )

    if (
        table.tenant_id != run.tenant_id
        or table.project_id != run.project_id
        or table.project_branch_id not in (None, run.project_branch_id)
    ):
        raise ManagedPipelineValidationError("Ontology source is outside pipeline scope")
    schema_repins = repin_compatible_mappings(
        session, datatable=table, tenant_id=run.tenant_id, project_id=run.project_id
    )
    policy = resolve_projection_policy(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )
    contract = compile_ontology_contract(
        session,
        resolved_policy=policy,
        project_id=run.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )
    if contract.blocking_errors and contract.mode != CONTRACT_MODE_DISABLED:
        raise ManagedPipelineValidationError("; ".join(contract.blocking_errors))
    event = build_domain_event(
        tenant_id=run.tenant_id,
        actor_id=run.actor_id,
        verb="datatable.materialized",
        asset_kind="datatable",
        asset_id=table.id,
        project_id=run.project_id,
        payload=build_materialization_event_payload(
            base={"source": "managed_pipeline"},
            producer_kind="managed_pipeline",
            producer_id=run.id,
            materialization_role=READINESS_ROLE,
            target_asset_kind=AssetKind.DATATABLE,
            target_asset_id=table.id,
            target_mode="reference_existing",
            transaction_id=table.live_transaction_id,
            materialization_context={
                "managed_pipeline_run_id": str(run.id),
                "managed_pipeline_node_key": node_key,
            },
        ),
    )
    requests = (
        ()
        if contract.mode == CONTRACT_MODE_DISABLED
        else projection_requests_for_datatable_event(
            session, event, allow_terminal_only=True, policy=policy
        )
    )
    results = []
    for request in requests:
        if request.asset_key == "tabular_agent_entities":
            from .row_agent_readiness import row_agent_request

            results.append(
                row_agent_request(
                    session, run=run, table=table, node_key=node_key, contract=contract
                )
            )
            continue
        if request.asset_key != "tabular_ontology":
            raise ManagedPipelineValidationError("Unsupported table ontology projector")
        mapping = session.get(TabularOntologyMapping, uuid.UUID(str(request.partition_key)))
        if mapping is None:
            raise ManagedPipelineValidationError("Approved ontology mapping disappeared")
        evidence = mapping_request(
            session,
            run=run,
            table=table,
            mapping=mapping,
            node_key=node_key,
            metadata={
                **dict(request.metadata or {}),
                "pipeline_ontology_policy_fingerprint": policy_fingerprint(policy, contract),
            },
        )
        if repin := schema_repins.get(mapping.id):
            evidence["schema_repin"] = repin
        results.append(evidence)
    if not results and contract.mode != CONTRACT_MODE_DISABLED:
        raise ManagedPipelineValidationError(
            "Ontology policy does not permit this checkpoint; "
            "enable its mapping projection before running this node"
        )
    if not results:
        results.append(
            {
                "role": READINESS_ROLE,
                "node_key": node_key,
                "source_asset_id": str(table.id),
                "status": "completed",
                "reason": "Ontology contract disabled"
                if contract.mode == CONTRACT_MODE_DISABLED
                else "No event-enabled ontology mappings",
            }
        )
    return results
