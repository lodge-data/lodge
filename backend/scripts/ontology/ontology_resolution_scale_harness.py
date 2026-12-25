"""Rollback-only identity-resolution scale harness for live-sized projects.

Runs contract-backed resolution inside savepoints to expose contract risk,
block skew, and revision compile costs without committing writes.
"""

from __future__ import annotations

import time
import uuid
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.models.access.users import User  # noqa: F401
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.events.domain_events import DomainEvent  # noqa: F401
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevisionMembership,
    EntityResolutionContract,
)
from backend.models.knowledge.ontology_entity_contributions import (
    OntologyEntityContribution,  # noqa: F401
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode  # noqa: F401
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contracts import (
    ensure_resolution_contract,
    validate_resolution_contract,
)
from backend.modules.ontology.identity_resolution.profiles import (
    resolution_profile_from_metadata,
    resolution_profile_manifest,
)
from backend.modules.ontology.identity_resolution.runs.runs import run_contract_resolution
from backend.modules.ontology.identity_resolution.samples import candidate_sample_payloads
from backend.modules.ontology.identity_resolution.source_contracts.source_contract_store import (
    ensure_source_defined_resolution_contracts_for_project,
)
from backend.modules.ontology.identity_resolution.types import (
    DEFAULT_SHARED_IDENTIFIER_UNSAFE_ENTITY_TYPES,
    InvalidResolutionContractError,
    _normalize_key,
    entity_unique_composite_key_specs,
)
from backend.scripts.ontology.ontology_resolution_scale_harness_helpers import (
    auto_repair_source_composite_keys_from_run,
    candidate_source_kind_counts,
)


def collect_resolution_scale_harness(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    entity_types: list[str] | None = None,
    audit_only: bool = False,
    apply_auto_merge: bool = True,
    sample_size: int = 10,
    max_entity_types: int | None = None,
    sync_source_defined_contracts: bool = True,
    auto_repair_source_composite_keys: bool = False,
) -> dict[str, Any]:
    project = _resolve_project(session, project_id)
    if project is None:
        return {"project": None, "error": "no project with active entities found"}
    selected_types = [_normalize_key(item) for item in entity_types or []]
    active_types = _active_entity_types(session, project)
    if selected_types:
        active_types = [row for row in active_types if row["entity_type"] in selected_types]
    if max_entity_types is not None:
        active_types = active_types[:max_entity_types]
    synced_contracts = _sync_source_defined_contracts(
        session,
        project=project,
        selected_types=selected_types,
        enabled=sync_source_defined_contracts,
    )

    rows = []
    failures: list[dict[str, Any]] = []
    for entity_row in active_types:
        entity_type = str(entity_row["entity_type"])
        nested = session.begin_nested()
        try:
            result = _run_entity_type(
                session,
                project=project,
                entity_type=entity_type,
                entity_count=int(entity_row["count"]),
                audit_only=audit_only,
                apply_auto_merge=apply_auto_merge,
                sample_size=sample_size,
                auto_repair_source_composite_keys=auto_repair_source_composite_keys,
            )
            failures.extend(
                {"entity_type": entity_type, "reason": reason}
                for reason in result.get("gate_failures", [])
            )
            rows.append(result)
        except Exception as exc:  # pragma: no cover - defensive script guard
            rows.append(
                {
                    "entity_type": entity_type,
                    "active_entities": int(entity_row["count"]),
                    "status": "error",
                    "error": str(exc),
                }
            )
            failures.append({"entity_type": entity_type, "reason": str(exc)})
        finally:
            nested.rollback()
            session.expire_all()
    session.rollback()
    return {
        "project": {
            "id": str(project.id),
            "tenant_id": str(project.tenant_id) if project.tenant_id else None,
            "name": getattr(project, "name", None),
        },
        "options": {
            "audit_only": audit_only,
            "apply_auto_merge": apply_auto_merge,
            "sample_size": sample_size,
            "rolled_back": True,
            "source_defined_contract_sync": sync_source_defined_contracts,
            "source_defined_contracts_synced": len(synced_contracts),
            "auto_repair_source_composite_keys": auto_repair_source_composite_keys,
        },
        "gate_status": "pass" if not failures else "fail",
        "gate_failures": failures,
        "entity_types": rows,
    }


def _run_entity_type(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    entity_count: int,
    audit_only: bool,
    apply_auto_merge: bool,
    sample_size: int,
    auto_repair_source_composite_keys: bool,
) -> dict[str, Any]:
    contract = ensure_resolution_contract(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
    )
    contract_error = _contract_validation_error(contract)
    duplicate_blocks = _duplicate_identifier_blocks(session, project, entity_type=entity_type)
    row: dict[str, Any] = {
        "entity_type": entity_type,
        "active_entities": entity_count,
        "duplicate_identifier_blocks": duplicate_blocks,
        "contract": _contract_payload(contract),
        "status": "audit_only" if audit_only else "pending",
        "gate_failures": _contract_gate_failures(contract, duplicate_blocks, contract_error),
    }
    if contract_error:
        row["status"] = "invalid_contract"
        row["contract_validation_error"] = contract_error
        return row
    if audit_only:
        return row

    started = time.perf_counter()
    stdout_buffer = StringIO()
    stderr_buffer = StringIO()
    with redirect_stdout(stdout_buffer), redirect_stderr(stderr_buffer):
        result = run_contract_resolution(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            apply_auto_merge=apply_auto_merge,
        )
    duration_sec = time.perf_counter() - started
    captured_output = _captured_output_lines(stdout_buffer, stderr_buffer)
    source_kind_counts = candidate_source_kind_counts(result)
    run_payload: dict[str, Any] = {
        "id": str(result.run.id),
        "status": result.run.status,
        "duration_sec": round(duration_sec, 3),
        "counts": dict(result.run.counts or {}),
        "activation_gate": dict((result.run.metadata_json or {}).get("activation_gate") or {}),
        "candidate_summary": dict((result.run.metadata_json or {}).get("candidate_summary") or {}),
        "candidate_source_kind_counts": source_kind_counts,
        "samples": candidate_sample_payloads(
            session,
            project=project,
            candidates=result.candidates,
            sample_size=sample_size,
        ),
    }
    if captured_output:
        run_payload["captured_output_line_count"] = len(captured_output)
        run_payload["captured_output_sample"] = captured_output[:sample_size]
    if result.graph_revision is not None:
        table_rows = session.exec(
            select(func.count(col(EntityGraphRevisionMembership.id))).where(
                col(EntityGraphRevisionMembership.revision_id) == result.graph_revision.id
            )
        ).one()
        run_payload["graph_revision"] = {
            "id": str(result.graph_revision.id),
            "status": result.graph_revision.status,
            "membership_mode": (result.graph_revision.metadata_json or {}).get("membership_mode"),
            "membership_count": (result.graph_revision.metadata_json or {}).get("membership_count"),
            "membership_table_rows": int(table_rows or 0),
        }
    else:
        run_payload["graph_revision"] = None
    if auto_repair_source_composite_keys:
        repairs = auto_repair_source_composite_keys_from_run(
            session,
            project=project,
            contract=contract,
            run_payload=run_payload,
        )
        if repairs:
            rerun = _run_entity_type(
                session,
                project=project,
                entity_type=entity_type,
                entity_count=entity_count,
                audit_only=audit_only,
                apply_auto_merge=apply_auto_merge,
                sample_size=sample_size,
                auto_repair_source_composite_keys=False,
            )
            rerun["source_composite_key_auto_repair"] = {
                "repairs": repairs,
                "initial_activation_gate": run_payload["activation_gate"],
                "initial_counts": run_payload["counts"],
            }
            return rerun
    row["run"] = run_payload
    row["status"] = "completed"
    row["gate_failures"].extend(_run_gate_failures(entity_type, run_payload, contract))
    return row


def _captured_output_lines(
    stdout_buffer: StringIO,
    stderr_buffer: StringIO,
) -> list[str]:
    lines: list[str] = []
    for stream_name, buffer in (("stdout", stdout_buffer), ("stderr", stderr_buffer)):
        for line in buffer.getvalue().splitlines():
            stripped = line.strip()
            if stripped:
                lines.append(f"{stream_name}: {stripped}")
    return lines


def _contract_validation_error(contract: EntityResolutionContract) -> str | None:
    try:
        validate_resolution_contract(
            entity_type_name=contract.entity_type_name,
            hard_identifier_namespaces=contract.hard_identifier_namespaces or [],
            weak_identifier_namespaces=contract.weak_identifier_namespaces or [],
            strategy=contract.strategy,
            qa_sample_size=contract.qa_sample_size,
            identifier_role_config=contract.identifier_role_config or {},
            composite_key_config=contract.composite_key_config or {},
            activation_gate_config=contract.activation_gate_config or {},
        )
    except InvalidResolutionContractError as exc:
        return str(exc)
    return None


def _contract_gate_failures(
    contract: EntityResolutionContract,
    duplicate_blocks: list[dict[str, Any]],
    contract_error: str | None,
) -> list[str]:
    failures: list[str] = []
    if contract_error:
        failures.append(f"invalid contract: {contract_error}")
    if (
        _is_row_fact_type(contract.entity_type_name)
        and duplicate_blocks
        and contract.strategy != "disabled"
        and not entity_unique_composite_key_specs(contract)
    ):
        failures.append("row/fact type has duplicate identifiers without a composite key")
    if contract.strategy == "disabled" and (
        contract.hard_identifier_namespaces or contract.weak_identifier_namespaces
    ):
        failures.append("disabled contract still declares identifier namespaces")
    return failures


def _run_gate_failures(
    entity_type: str,
    run_payload: dict[str, Any],
    contract: EntityResolutionContract,
) -> list[str]:
    counts = dict(run_payload.get("counts") or {})
    source_counts = dict(run_payload.get("candidate_source_kind_counts") or {})
    activation_gate = dict(run_payload.get("activation_gate") or {})
    failures: list[str] = []
    if bool(counts.get("activation_gate_blocked")):
        reasons = activation_gate.get("reasons") or []
        reason_text = "; ".join(str(reason) for reason in reasons) or "no reason recorded"
        failures.append(f"activation gate blocked graph-changing run: {reason_text}")
    if _is_row_fact_type(entity_type) and int(counts.get("auto_merge", 0)) > 0:
        auto_merge_count = int(counts.get("auto_merge", 0))
        composite_auto_merge_count = int(source_counts.get("composite_key", 0))
        if composite_auto_merge_count != auto_merge_count or not entity_unique_composite_key_specs(
            contract
        ):
            failures.append("row/fact type produced non-composite auto-merge candidates")
    probabilistic_auto_merges = int(source_counts.get("splink_auto", 0)) + int(
        source_counts.get("heuristic_auto", 0)
    )
    if entity_type in {"person", "author"} and probabilistic_auto_merges > 0:
        failures.append("person/author produced probabilistic auto-merge candidates")
    if int(counts.get("review_samples_stored", 0)) > int(contract.qa_sample_size or 0):
        failures.append("review samples exceeded contract qa_sample_size")
    if run_payload.get("graph_revision") is not None:
        revision = dict(run_payload["graph_revision"])
        if int(revision.get("membership_table_rows") or 0) > int(
            revision.get("membership_count") or 0
        ):
            failures.append("revision stored more rows than effective memberships")
    return failures


def _resolve_project(session: Session, project_id: uuid.UUID | None) -> Project | None:
    if project_id is not None:
        return session.get(Project, project_id)
    row = session.execute(
        text(
            """
            SELECT project_id
            FROM entities
            WHERE archived_at IS NULL
            GROUP BY project_id
            ORDER BY count(*) DESC, project_id ASC
            LIMIT 1
            """
        )
    ).one_or_none()
    return session.get(Project, row[0]) if row is not None else None


def _active_entity_types(session: Session, project: Project) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"""
            SELECT e.entity_type, count(*)::bigint AS row_count
            FROM entities e
            WHERE e.project_id = :project_id
              AND {_tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
            GROUP BY e.entity_type
            ORDER BY row_count DESC, e.entity_type ASC
            """
        ),
        _base_params(project),
    ).all()
    return [{"entity_type": row.entity_type, "count": int(row.row_count)} for row in rows]


def _duplicate_identifier_blocks(
    session: Session,
    project: Project,
    *,
    entity_type: str,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"""
            WITH claim_entities AS (
                SELECT
                    c.namespace_name,
                    c.normalized_value,
                    count(DISTINCT c.entity_id)::bigint AS entity_count
                FROM entity_identifier_claims c
                JOIN entities e ON e.id = c.entity_id
                WHERE c.project_id = :project_id
                  AND {_tenant_predicate_sql("c")}
                  AND c.revoked_at IS NULL
                  AND c.entity_id IS NOT NULL
                  AND c.entity_type_name = :entity_type
                  AND e.project_id = :project_id
                  AND e.entity_type = :entity_type
                  AND e.archived_at IS NULL
                GROUP BY c.namespace_name, c.normalized_value
                HAVING count(DISTINCT c.entity_id) > 1
            )
            SELECT
                namespace_name,
                count(*)::bigint AS duplicate_blocks,
                sum(entity_count)::bigint AS duplicate_entities,
                max(entity_count)::bigint AS largest_block
            FROM claim_entities
            GROUP BY namespace_name
            ORDER BY duplicate_entities DESC, duplicate_blocks DESC, namespace_name ASC
            """
        ),
        {**_base_params(project), "entity_type": entity_type},
    ).all()
    return [
        {
            "namespace": row.namespace_name,
            "duplicate_blocks": int(row.duplicate_blocks),
            "duplicate_entities": int(row.duplicate_entities or 0),
            "largest_block": int(row.largest_block or 0),
        }
        for row in rows
    ]


def _contract_payload(contract: EntityResolutionContract) -> dict[str, Any]:
    profile = resolution_profile_from_metadata(contract.metadata_json, strategy=contract.strategy)
    return {
        "id": str(contract.id),
        "version": contract.version,
        "strategy": contract.strategy,
        "resolution_profile": profile,
        "resolution_profile_manifest": resolution_profile_manifest(profile),
        "hard_identifier_namespaces": list(contract.hard_identifier_namespaces or []),
        "weak_identifier_namespaces": list(contract.weak_identifier_namespaces or []),
        "identifier_role_config": dict(contract.identifier_role_config or {}),
        "composite_key_config": dict(contract.composite_key_config or {}),
        "qa_sample_size": contract.qa_sample_size,
        "activation_gate_config": dict(contract.activation_gate_config or {}),
        "candidate_storage_policy": dict(contract.candidate_storage_policy or {}),
        "cluster_validation_policy": dict(contract.cluster_validation_policy or {}),
        "default_contract": bool((contract.metadata_json or {}).get("default_contract")),
    }


def _sync_source_defined_contracts(
    session: Session,
    *,
    project: Project,
    selected_types: list[str],
    enabled: bool,
) -> list[EntityResolutionContract]:
    if not enabled:
        return []
    if not selected_types:
        return ensure_source_defined_resolution_contracts_for_project(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    contracts: list[EntityResolutionContract] = []
    for entity_type in selected_types:
        contracts.extend(
            ensure_source_defined_resolution_contracts_for_project(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=entity_type,
            )
        )
    return contracts


def _is_row_fact_type(entity_type: str) -> bool:
    row_fact_types = DEFAULT_SHARED_IDENTIFIER_UNSAFE_ENTITY_TYPES
    return entity_type.startswith("derived_") or entity_type in row_fact_types


def _tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def _base_params(project: Project) -> dict[str, Any]:
    return {"project_id": project.id, "tenant_id": project.tenant_id}


def main(argv: list[str] | None = None) -> int:
    from backend.scripts.ontology.ontology_resolution_scale_harness_cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
