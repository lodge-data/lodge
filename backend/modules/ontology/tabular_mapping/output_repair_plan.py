"""Admit scoped output repairs against unchanged inputs without rematerialization."""

import hashlib
import json
from copy import deepcopy

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import (
    ACTIVE_STATUSES,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.tabular_mapping.valid_time import VALID_TIME_KEYS

REPAIR = "output_repair"


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def require_scope(mapping, table):
    if mapping.status != "active" or table.archived_at is not None:
        raise ValueError("Repair requires an active mapping and source table.")
    if mapping.project_branch_id != current_project_branch_id():
        raise ValueError("Switch to the mapping's branch before repairing it.")
    if (mapping.datatable_id, mapping.project_id, mapping.tenant_id) != (
        table.id,
        table.project_id,
        table.tenant_id,
    ):
        raise ValueError("Mapping and table scopes differ.")


def latest_run(session, mapping):
    return session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
        )
        .order_by(
            col(TabularOntologyMaterializationRun.created_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
        .limit(1)
    ).first()


def scoped_params(mapping):
    return {
        "mapping": mapping.id,
        "tenant": mapping.tenant_id,
        "project": mapping.project_id,
        "branch": mapping.project_branch_id,
    }


BUNDLE_SCOPE = f"""mapping_id = :mapping AND tenant_id IS NOT DISTINCT FROM :tenant
    AND project_id = :project AND {
    same_scope_sql("project_branch_id", ":branch", left_table="tabular_relationship_bundles")
}"""


def require_repair_baseline(session: Session, *, mapping, table):
    require_scope(mapping, table)
    parent = latest_run(session, mapping)
    if parent is None or parent.status != "completed" or parent.failed_row_count or parent.failures:
        raise ValueError("Finish or resume the latest run before starting a new repair.")
    if (parent.tenant_id, parent.project_id, parent.project_branch_id, parent.datatable_id) != (
        mapping.tenant_id,
        mapping.project_id,
        mapping.project_branch_id,
        table.id,
    ) or parent.source_transaction_id != table.live_transaction_id:
        raise ValueError("Source changed since materialization; this repair cannot reuse it.")
    if parent.completed_at is None or _as_utc(parent.completed_at) < _as_utc(mapping.updated_at):
        raise ValueError(
            "Mapping changed since materialization; rebuild or restore its configuration first."
        )
    if parent.schema_fingerprint != mapping.schema_fingerprint:
        raise ValueError("Source schema changed since materialization.")
    return parent


def preview_repair(session: Session, *, mapping, table, ordinals: list[int]):
    parent = require_repair_baseline(session, mapping=mapping, table=table)
    relationships = (mapping.mapping_config or {}).get("relationship_mappings", [])
    if (
        not ordinals
        or len(set(ordinals)) != len(ordinals)
        or any(i < 0 or i >= len(relationships) for i in ordinals)
    ):
        raise ValueError("Select at least one valid relationship mapping.")
    legacy = session.exec(
        select(EntityTabularContribution.id)
        .where(
            EntityTabularContribution.mapping_id == mapping.id,
            col(EntityTabularContribution.relationship_id).is_not(None),
        )
        .limit(1)
    ).first()
    if legacy is not None:
        raise ValueError("These older relationship outputs require a rebuild to change dates.")
    # Bounded by one mapping's indexed bundles; fail visibly rather than hold an HTTP request.
    session.execute(text("SET LOCAL statement_timeout = '5s'"))
    counts = (
        session.execute(
            text(f"""SELECT count(*) AS bundles,
        coalesce(sum((SELECT count(*) FROM generate_subscripts(mapping_ordinals, 1) i
            WHERE mapping_ordinals[i] = ANY(:ordinals)
            AND (valid_from_values[i] IS NOT NULL
                OR valid_to_values[i] IS NOT NULL))), 0) AS relationships,
        max(updated_at) AS updated
        FROM tabular_relationship_bundles WHERE {BUNDLE_SCOPE}"""),
            {**scoped_params(mapping), "ordinals": ordinals},
        )
        .mappings()
        .one()
    )
    after = deepcopy(mapping.mapping_config)
    for i in ordinals:
        rel = after["relationship_mappings"][i]
        for key in VALID_TIME_KEYS:
            rel.pop(key, None)
        rel["valid_time_mode"] = "undated"
    plan = {
        "before_config": mapping.mapping_config,
        "after_config": after,
        "mapping_updated_at": mapping.updated_at.isoformat(),
        "parent_id": str(parent.id),
        "source_transaction_id": str(table.live_transaction_id),
        "ordinals": sorted(ordinals),
        "bundles": int(counts["bundles"]),
        "relationships": int(counts["relationships"]),
        "outputs_updated_at": str(counts["updated"]),
    }
    return plan, fingerprint(plan)


def enqueue_repair(
    session,
    *,
    mapping,
    table,
    actor_id,
    ordinals=None,
    summaries=None,
    token=None,
    resume_run_id=None,
    undo_run_id=None,
):
    require_scope(mapping, table)
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"tabular-materialization:mapping:{mapping.id}"},
    )
    latest = latest_run(session, mapping)
    if latest is not None and latest.status in ACTIVE_STATUSES:
        raise ValueError("A run is already active for this mapping.")
    if resume_run_id or undo_run_id:
        prior = session.get(TabularOntologyMaterializationRun, resume_run_id or undo_run_id)
        if (
            prior is None
            or latest is None
            or prior.id != latest.id
            or prior.mapping_id != mapping.id
        ):
            raise ValueError("Only the latest mapping repair can be resumed or undone.")
        plan = deepcopy((prior.execution_options or {}).get(REPAIR))
        if not plan:
            raise ValueError("This run is not an output repair.")
        if resume_run_id:
            if prior.status not in ("failed", "cancelled"):
                raise ValueError("Only interrupted repairs can resume.")
        else:
            expected_config = (
                plan["after_config"] if prior.status == "completed" else plan["before_config"]
            )
            if mapping.mapping_config != expected_config:
                raise ValueError("Mapping changed after repair; restoration cannot overwrite it.")
            if plan.get("undo_root_id"):
                raise ValueError("This restoration can be resumed but cannot be undone again.")
            plan = {
                **plan,
                "undo_root_id": plan["root_id"],
                "root_id": None,
                "before_config": mapping.mapping_config,
                "after_config": plan["before_config"],
            }
    else:
        if summaries is not None:
            from backend.modules.ontology.tabular_mapping.summary_repair import preview_summaries

            plan, expected = preview_summaries(
                session, mapping=mapping, table=table, summaries=summaries
            )
        else:
            plan, expected = preview_repair(
                session, mapping=mapping, table=table, ordinals=ordinals
            )
        if token != expected:
            raise ValueError("The preview changed. Review a fresh preview before applying.")
    if (
        mapping.mapping_config != plan["before_config"]
        or str(table.live_transaction_id) != plan["source_transaction_id"]
    ):
        raise ValueError("Mapping or source changed; this saved repair is no longer eligible.")
    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=mapping.tenant_id,
        actor_id=actor_id,
        force_rebuild=True,
    )
    plan["root_id"] = plan.get("root_id") or str(run.id)
    run.execution_options = {**run.execution_options, REPAIR: plan}
    run.rows_total = plan["bundles"]
    session.add(run)
    return run
