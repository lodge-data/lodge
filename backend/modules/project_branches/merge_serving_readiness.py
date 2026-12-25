"""Readiness: nothing the merge promotes may name a model deployment Main cannot see.

Releasing and deploying a model is Main's own decision: a branch's releases and
deployments stay with the branch (``BRANCH_HISTORY_TABLES``) and are deleted by
its purge. So a merge must not carry configuration that points at one. A model
inference operation type (``adapter_config.deployment_id``) or a resolution
contract with a configured scorer (``metadata_json.learned_scorer_deployment_id``)
or governed embedder (``splink_blocking_config.embedding_deployment_id``) that
names a branch deployment would reach Main naming a deployment Main cannot
read, and every run of it would fail ("model deployment belongs to a different
project branch"). A live branch deployment is refused separately, as a runtime
still running (``branch_checks_global``), and the purge itself refuses one
(``purge._refuse_live_deployments``): its cloud app would keep serving, and
billing, after its row was deleted.

Only enabled contract versions count. A disabled version is history: with no
version in force a run of it is refused (``common._verify_contract_scope``),
and with one in force it runs only while it fingerprints the same
(``contract_preflight._verify_contract_in_force``). The fingerprint covers the
deployment a contract names, so a disabled version that could still run names
the same deployment as the enabled one, which this check reports itself.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.branch_checks_global import check

_CITATIONS = (
    (
        "operation type",
        "ontology_operation_type_definitions",
        "cited.name",
        "cited.adapter_config ->> 'deployment_id'",
    ),
    (
        "resolution contract scorer",
        "entity_resolution_contracts",
        "cited.entity_type_name",
        "cited.metadata_json ->> 'learned_scorer_deployment_id'",
    ),
    (
        "resolution contract embedder",
        "entity_resolution_contracts",
        "cited.entity_type_name",
        "cited.splink_blocking_config ->> 'embedding_deployment_id'",
    ),
)
_UUID = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


def serving_citation_check(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    examples: list[str] = []
    for label, table, name, deployment in _CITATIONS:
        runnable = " AND cited.enabled" if table == "entity_resolution_contracts" else ""
        rows = session.execute(
            text(
                f"SELECT {name} AS name, deployment.id FROM {table} cited "
                f"CROSS JOIN LATERAL (SELECT CASE WHEN {deployment} ~ '{_UUID}' "
                f"THEN ({deployment})::uuid END AS id) named "
                "JOIN model_deployments deployment ON deployment.id = named.id "
                "WHERE cited.project_branch_id = :branch "
                f"AND NOT {main_owned_sql('deployment', table='model_deployments')}"
                f"{runnable}"
            ),
            {"branch": branch.id},
        ).all()
        examples.extend(f"{label} {row.name}: deployment {row.id}" for row in rows)
    return check(
        "serving_citations",
        not examples,
        "Promoted configuration names only Main model deployments"
        if not examples
        else (
            f"{len(examples)} operation type(s) or resolution contract(s) name a model "
            "deployment made on this branch; deploy the model on Main and point them at "
            "that deployment, or discard them"
        ),
        examples=examples[:5],
        count=len(examples),
    )


__all__ = ["serving_citation_check"]
