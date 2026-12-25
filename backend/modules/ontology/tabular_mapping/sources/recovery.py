"""Recover missing tabular source transactions from durable evidence."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import set_current_tenant_id
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.transactions import commit_snapshot
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets.types import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.tabular_mapping.sources.health import datatable_source_health
from backend.modules.ontology.tabular_mapping.sources.health_constants import (
    SOURCE_HEALTH_METADATA_KEY,
)
from backend.modules.ontology.tabular_mapping.sources.mapping_scope import (
    is_deactivated_unreadable_mapping,
    source_repair_mapping_rows,
)
from backend.modules.ontology.tabular_mapping.sources.recovery_metadata import (
    SOURCE_RECOVERY_METADATA_KEY,
    optional_uuid,
    recovery_proof_old_transaction_id,
)
from backend.modules.ontology.tabular_mapping.sources.recovery_provenance import (
    dataframe_from_provenance,
    full_provenance_row_stats,
)


def recover_project_tabular_sources(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    apply: bool,
    max_details: int = 100,
) -> dict[str, Any]:
    """Recover active mapping source transactions when exact evidence exists.

    Recovery is deliberately conservative. A missing source is restored from
    ontology provenance only when contribution rows contain every declared
    user-visible DataTable column and the full-row contribution count equals
    the DataTable's row_count. Anything partial remains skipped so operators
    can rerun the upstream connector or transform instead of masking data loss.
    """

    set_current_tenant_id(project.tenant_id)
    backend = get_object_storage()
    rows = source_repair_mapping_rows(
        session,
        project=project,
        include_deactivated_unreadable=True,
    )
    recovered: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    scanned = 0
    recoverable = 0
    total_recovered_rows = 0

    for mapping, datatable in rows:
        health = datatable_source_health(session, datatable=datatable, backend=backend)
        if health["status"] not in {"unreadable", "degraded"}:
            continue
        scanned += 1
        plan = _recovery_plan(session, mapping=mapping, datatable=datatable, health=health)
        if not plan["recoverable"]:
            if len(skipped) < max_details:
                skipped.append(_detail(mapping, datatable, plan))
            continue

        recoverable += 1
        if apply:
            commit = _apply_recovery(
                session,
                project=project,
                mapping=mapping,
                datatable=datatable,
                plan=plan,
                actor_id=actor_id,
            )
            total_recovered_rows += int(commit["row_count"])
            plan = {**plan, **commit}
        else:
            total_recovered_rows += int(plan["row_count"])
        if len(recovered) < max_details:
            recovered.append(_detail(mapping, datatable, plan))

    return {
        "active_problem_sources_scanned": scanned,
        "recoverable_mappings": recoverable,
        "recovered_mappings": recoverable if apply else 0,
        "recovered_rows": total_recovered_rows if apply else 0,
        "recoverable_rows": total_recovered_rows,
        "details": recovered,
        "details_truncated": max(recoverable - len(recovered), 0),
        "skipped": skipped,
        "skipped_truncated": max(scanned - recoverable - len(skipped), 0),
    }


def _recovery_plan(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    health: dict[str, Any],
) -> dict[str, Any]:
    return _provenance_plan(session, mapping=mapping, datatable=datatable, health=health)


def _provenance_plan(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    health: dict[str, Any],
) -> dict[str, Any]:
    source_run = _latest_completed_source_run(session, mapping=mapping, datatable=datatable)
    if source_run is None:
        return _not_recoverable("no completed materialization run has source provenance", health)
    visible_columns = _visible_column_names(datatable)
    if not visible_columns:
        return _not_recoverable("DataTable has no user-visible columns", health)
    row_stats = full_provenance_row_stats(
        session,
        mapping_id=mapping.id,
        datatable_id=datatable.id,
        materialization_run_id=source_run.id,
        visible_columns=visible_columns,
    )
    full_rows = int(row_stats["row_count"])
    expected_rows = int(datatable.row_count or 0)
    if full_rows != expected_rows:
        return _not_recoverable(
            f"full provenance rows {full_rows} do not match DataTable row_count {expected_rows}",
            health,
            mode="ontology_provenance_snapshot",
            row_count=full_rows,
        )
    return {
        "recoverable": True,
        "mode": "ontology_provenance_snapshot",
        "reason": "contribution provenance contains every declared source column and row",
        "source_health": health,
        "row_count": full_rows,
        "materialization_run_id": str(source_run.id),
        "source_transaction_id": (
            str(source_run.source_transaction_id) if source_run.source_transaction_id else None
        ),
    }


def _apply_recovery(
    session: Session,
    *,
    project: Project,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    plan: dict[str, Any],
    actor_id: uuid.UUID | None,
) -> dict[str, Any]:
    replaced_transaction_id = datatable.live_transaction_id
    proof_old_transaction_id = optional_uuid(plan.get("source_transaction_id"))
    if proof_old_transaction_id is None:
        proof_old_transaction_id = recovery_proof_old_transaction_id(
            mapping.mapping_config,
            current_live_transaction_id=replaced_transaction_id,
        )
    if plan["mode"] == "ontology_provenance_snapshot":
        df = dataframe_from_provenance(
            session,
            mapping_id=mapping.id,
            datatable_id=datatable.id,
            materialization_run_id=uuid.UUID(plan["materialization_run_id"]),
            visible_columns=_visible_column_names(datatable),
        )
        df = _align_recovered_frame(df, datatable=datatable, mapping_id=mapping.id)
    else:  # pragma: no cover - defensive guard for future modes.
        raise ValueError(f"unsupported tabular source recovery mode {plan['mode']!r}")

    expected_rows = int(datatable.row_count or 0)
    if len(df) != expected_rows:
        raise ValueError(
            f"recovered DataFrame row count {len(df)} does not match DataTable {expected_rows}"
        )
    proof_old_id = str(proof_old_transaction_id) if proof_old_transaction_id else None
    replaced_id = str(replaced_transaction_id) if replaced_transaction_id else None

    result = commit_snapshot(
        session,
        datatable_id=datatable.id,
        df=df,
        schema_snapshot=_schema_snapshot(datatable),
        idempotency_key=_recovery_idempotency_key(
            mapping,
            datatable,
            plan,
            old_transaction_id=replaced_transaction_id,
        ),
        committed_by=actor_id,
        message=f"recovered source transaction via {plan['mode']}",
        materialization_context={
            "source": "ontology_tabular_source_recovery",
            "mapping_id": str(mapping.id),
            "mode": plan["mode"],
            "old_transaction_id": proof_old_id,
            "replaced_transaction_id": replaced_id,
        },
    )

    metadata = {
        "mode": plan["mode"],
        "recovered_at": datetime.now(timezone.utc).isoformat(),
        "old_transaction_id": proof_old_id,
        "replaced_transaction_id": replaced_id,
        "new_transaction_id": str(result.transaction_id),
        "row_count": result.row_count,
        "source_health_reason": (plan.get("source_health") or {}).get("reason"),
        "materialization_run_id": plan.get("materialization_run_id"),
        "source_transaction_id": plan.get("source_transaction_id"),
    }
    reactivate_mapping = (
        mapping.status != "active" and is_deactivated_unreadable_mapping(mapping)
    )
    config = dict(mapping.mapping_config or {})
    if reactivate_mapping:
        config.pop(SOURCE_HEALTH_METADATA_KEY, None)
    config[SOURCE_RECOVERY_METADATA_KEY] = metadata
    mapping.mapping_config = config
    if reactivate_mapping:
        mapping.status = "active"
        mapping.approved_at = datetime.now(timezone.utc)
        mapping.approved_by = actor_id
    session.add(mapping)
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            verb="ontology.tabular.source.recovered",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=datatable.id,
            project_id=project.id,
            payload={
                "mapping_id": str(mapping.id),
                "datatable_id": str(datatable.id),
                "mapping_reactivated": reactivate_mapping,
                **metadata,
            },
        ),
    )
    session.flush()
    return {
        "transaction_id": str(result.transaction_id),
        "parquet_object_key": result.parquet_object_key,
        "row_count": result.row_count,
        "mapping_reactivated": reactivate_mapping,
    }


def _align_recovered_frame(
    df: pd.DataFrame,
    *,
    datatable: DataTable,
    mapping_id: uuid.UUID | None = None,
) -> pd.DataFrame:
    all_columns = _column_names(datatable)
    for name in all_columns:
        if name in df.columns:
            continue
        if name == INTERNAL_ROW_ID_COLUMN:
            prefix = f"recovered:{mapping_id or datatable.id}"
            df[name] = [f"{prefix}:{idx}" for idx in range(len(df))]
        else:
            df[name] = None
    return df[all_columns]


def _column_names(datatable: DataTable) -> list[str]:
    return [
        str(column.get("name"))
        for column in (datatable.columns or [])
        if isinstance(column, dict) and column.get("name")
    ]


def _visible_column_names(datatable: DataTable) -> list[str]:
    return [name for name in _column_names(datatable) if not name.startswith("__")]


def _schema_snapshot(datatable: DataTable) -> list[dict[str, str]]:
    return [
        {"name": str(column.get("name")), "type": str(column.get("type") or "TEXT")}
        for column in (datatable.columns or [])
        if isinstance(column, dict) and column.get("name")
    ]


def _recovery_idempotency_key(
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    plan: dict[str, Any],
    *,
    old_transaction_id: uuid.UUID | None,
) -> str:
    payload = {
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "mode": plan["mode"],
        "old_transaction_id": str(old_transaction_id) if old_transaction_id else None,
        "materialization_run_id": plan.get("materialization_run_id"),
        "source_transaction_id": plan.get("source_transaction_id"),
        "row_count": int(plan["row_count"]),
        "columns": _column_names(datatable),
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return f"source-recovery:{digest[:32]}"


def _not_recoverable(
    reason: str,
    health: dict[str, Any],
    *,
    mode: str | None = None,
    row_count: int = 0,
) -> dict[str, Any]:
    return {
        "recoverable": False,
        "mode": mode,
        "reason": reason,
        "source_health": health,
        "row_count": row_count,
    }


def _latest_completed_source_run(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
) -> TabularOntologyMaterializationRun | None:
    stmt = (
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id) == mapping.id)
        .where(col(TabularOntologyMaterializationRun.datatable_id) == datatable.id)
        .where(col(TabularOntologyMaterializationRun.status) == "completed")
        .where(col(TabularOntologyMaterializationRun.source_transaction_id).is_not(None))
        .order_by(
            col(TabularOntologyMaterializationRun.completed_at).desc(),
            col(TabularOntologyMaterializationRun.started_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
    )
    if mapping.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMaterializationRun.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMaterializationRun.tenant_id) == mapping.tenant_id)
    return session.exec(stmt).first()


def _detail(
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    plan: dict[str, Any],
) -> dict[str, Any]:
    return {
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "mapping_name": mapping.name,
        "datatable_name": datatable.display_name,
        "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
        "recoverable": bool(plan["recoverable"]),
        "mode": plan.get("mode"),
        "reason": plan.get("reason"),
        "row_count": int(plan.get("row_count") or 0),
        "transaction_id": plan.get("transaction_id"),
        "mapping_reactivated": bool(plan.get("mapping_reactivated")),
    }
