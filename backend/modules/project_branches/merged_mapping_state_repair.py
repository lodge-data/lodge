"""Carry a merged branch's mapping materialization state to Main after the merge.

Merges since ``merge_mapping_runs`` do this in the flip. A branch merged before
it left each promoted mapping on Main with no run history (its runs kept the
branch label), with ``updated_at`` bumped by the promotion, and usually with
failed Main full attempts since. ``plan_repairs`` reads that state and says,
per mapping, what an apply changes and what Main's next run will be;
``apply_repair`` changes it, one transaction per mapping.

The operator script ``backend/scripts/repairs/repair_merged_materialization_baselines.py``
documents exactly what is written.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, cast

from sqlalchemy import text
from sqlalchemy.engine import CursorResult
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by, owner_of
from backend.models.base import utcnow
from backend.models.project_branches import (
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.models.project_main_members import ProjectMainMember
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_baseline import (
    SUPERSEDED_ATTEMPT_OPTION,
    attempt_superseded,
)
from backend.modules.project_branches.commit_tree import commit_tree, resource_entry_history
from backend.modules.project_branches.merge_layered_plan import uuid_array
from backend.modules.project_branches.merge_mapping_runs import promote_mapping_run_history

MAPPING_KIND = "tabular_ontology_mapping"
_ACTIVE = ("queued", "running", "stalled")
#: Each probe is one index lookup: a hit means the attempt wrote graph output.
_OUTPUT_PROBES = {
    "contributions": (
        "SELECT 1 FROM entity_tabular_contributions WHERE materialization_run_id = :run LIMIT 1"
    ),
    "property_provenance": (
        "SELECT 1 FROM ontology_property_provenance "
        "WHERE mapping_id = :mapping AND materialization_run_id = :run LIMIT 1"
    ),
    "projected_entities": (
        "SELECT 1 FROM entities WHERE projection_run_id IN (SELECT id FROM "
        "ontology_projection_runs WHERE project_id = :project AND source_asset_id = :datatable "
        "AND metadata_json->>'tabular_materialization_run_id' = :run_text) LIMIT 1"
    ),
    "committed_output_batches": (
        "SELECT 1 FROM tabular_materialization_run_cursors "
        "WHERE run_id = :run AND rows_committed > 0 LIMIT 1"
    ),
}


@dataclass
class MappingRepair:
    mapping_id: uuid.UUID
    name: str = ""
    outcome: str = "repair"
    next_run: str = "full"
    reasons: list[str] = field(default_factory=list)
    branch_runs: int = 0
    carried_run_id: uuid.UUID | None = None
    carried_source_transaction_id: uuid.UUID | None = None
    live_transaction_id: uuid.UUID | None = None
    updated_at_observed: datetime | None = None
    updated_at_restored: datetime | None = None
    updated_at_evidence: str | None = None
    superseded_attempts: list[uuid.UUID] = field(default_factory=list)
    unproven_attempts: dict[str, list[str]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(asdict(self), default=str))


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _member(session: Session, branch_id: uuid.UUID) -> ProjectMainMember:
    member = session.get(ProjectMainMember, branch_id)
    if member is None or member.state != "member":
        raise ValueError(f"branch {branch_id} is not a merged Main member")
    return member


def _mapping_changes(
    session: Session, branch_id: uuid.UUID
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """(branch-created, copy-on-write) mappings the merge promoted, from the member ledger."""

    rows = session.exec(
        select(ProjectBranchChange)
        .where(
            col(ProjectBranchChange.branch_id) == branch_id,
            col(ProjectBranchChange.resource_kind) == MAPPING_KIND,
            col(ProjectBranchChange.change_type) != "deleted",
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    created = sorted(r.resource_id for r in rows if r.resource_id == r.logical_resource_id)
    copies = sorted(r.logical_resource_id for r in rows if r.resource_id != r.logical_resource_id)
    return created, copies


def _runs(session: Session, mapping_id: uuid.UUID) -> list[TabularOntologyMaterializationRun]:
    return list(
        session.exec(
            select(TabularOntologyMaterializationRun)
            .where(col(TabularOntologyMaterializationRun.mapping_id) == mapping_id)
            .order_by(col(TabularOntologyMaterializationRun.started_at).desc())
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _certified(run: TabularOntologyMaterializationRun) -> bool:
    return (
        run.status == "completed"
        and not run.failed_row_count
        and not run.failures
        and run.completed_at is not None
        and run.source_transaction_id is not None
    )


def _output_written(
    session: Session, run: TabularOntologyMaterializationRun, mapping: TabularOntologyMapping
) -> list[str]:
    params = {
        "run": run.id,
        "run_text": str(run.id),
        "mapping": mapping.id,
        "project": mapping.project_id,
        "datatable": run.datatable_id,
    }
    return [
        name
        for name, sql in _OUTPUT_PROBES.items()
        if session.execute(text(sql), params).first() is not None
    ]


def _coverage_matches(
    session: Session, run: TabularOntologyMaterializationRun, mapping: TabularOntologyMapping
) -> bool:
    """The run's typed-coverage certificate hashes today's mapping config and schema."""

    from backend.modules.ontology.tabular_mapping.property_index_coverage import (
        COVERAGE_OPTION,
        coverage_inputs,
    )

    certificate = (run.execution_options or {}).get(COVERAGE_OPTION)
    if not isinstance(certificate, dict) or run.completed_at is None:
        return False
    # An unattached copy labelled as Main: coverage_inputs requires the run and
    # mapping to share an owner, and planning must not write.
    as_main = TabularOntologyMaterializationRun(
        **{**run.model_dump(), "project_branch_id": owner_of(mapping)}
    )
    try:
        inputs = coverage_inputs(session, as_main)
    except ValueError:
        return False
    return certificate.get("fingerprint") == inputs["fingerprint"]


def _entry_times(
    session: Session, commit: ProjectBranchCommit, mapping_ids: list[uuid.UUID]
) -> dict[uuid.UUID, datetime]:
    """When the branch first committed each mapping's final (merged) content.

    Later commits rewrite an entry with the same fingerprint when the row was
    written again without changing; walk back through those to the first.
    """

    if not mapping_ids:
        return {}
    final = {
        resource_id: fingerprint
        for resource_id, fingerprint in commit_tree(
            session,
            commit,
            columns=("resource_id", "fingerprint"),
            keys=[(MAPPING_KIND, mapping_id) for mapping_id in mapping_ids],
        )
    }
    history = resource_entry_history(session, commit.branch_id, MAPPING_KIND, list(final))
    first: dict[uuid.UUID, datetime] = {}
    settled: set[uuid.UUID] = set()
    for resource_id, fingerprint, created_at in history:
        if resource_id in settled:
            continue
        if fingerprint != final[resource_id]:
            settled.add(resource_id)
            continue
        first[resource_id] = _utc(created_at)
    return first


def _dependency_values(
    carried: dict[uuid.UUID, TabularOntologyMaterializationRun],
    entry_times: dict[uuid.UUID, datetime],
) -> dict[uuid.UUID, set[str]]:
    """The exact ``updated_at`` dependents recorded for each mapping, after its final content."""

    values: dict[uuid.UUID, set[str]] = {}
    for dependent in carried.values():
        for pin in (dependent.execution_options or {}).get(
            "relationship_dependency_fingerprint"
        ) or []:
            try:
                mapping_id = uuid.UUID(str(pin.get("mapping_id")))
            except ValueError:
                continue
            final = entry_times.get(mapping_id)
            if (
                final is not None
                and _utc(dependent.started_at) >= final
                and pin.get("mapping_updated_at")
            ):
                values.setdefault(mapping_id, set()).add(str(pin["mapping_updated_at"]))
    return values


def plan_repairs(
    session: Session, branch_id: uuid.UUID, *, only: set[uuid.UUID] | None = None
) -> tuple[list[MappingRepair], list[uuid.UUID]]:
    """Per-mapping repairs for a merged branch, and the copy-on-write mappings it skips."""

    member = _member(session, branch_id)
    merge_run = session.get(ProjectBranchMergeRun, member.merge_run_id)
    commit = session.get(ProjectBranchCommit, member.commit_id)
    if merge_run is None or commit is None:
        raise ValueError("the member's merge run or commit is gone")
    merged_at = _utc(merge_run.completed_at or member.joined_at)
    created, copies = _mapping_changes(session, branch_id)
    if only is not None:
        created = [mapping_id for mapping_id in created if mapping_id in only]
    history = {mapping_id: _runs(session, mapping_id) for mapping_id in created}
    carried = {
        mapping_id: run
        for mapping_id, runs in history.items()
        if (run := next((r for r in runs if is_owned_by(r, branch_id) and _certified(r)), None))
    }
    entry_times = _entry_times(session, commit, created)
    dependency_values = _dependency_values(carried, entry_times)
    repairs = [
        _plan_mapping(
            session,
            branch_id,
            mapping_id,
            history[mapping_id],
            carried.get(mapping_id),
            entry_times.get(mapping_id),
            dependency_values.get(mapping_id, set()),
            merged_at,
        )
        for mapping_id in created
    ]
    return repairs, copies


def _plan_mapping(
    session: Session,
    branch_id: uuid.UUID,
    mapping_id: uuid.UUID,
    runs: list[TabularOntologyMaterializationRun],
    carried: TabularOntologyMaterializationRun | None,
    final_content_at: datetime | None,
    dependency_values: set[str],
    merged_at: datetime,
) -> MappingRepair:
    repair = MappingRepair(mapping_id=mapping_id)
    mapping = session.get(TabularOntologyMapping, mapping_id)
    if mapping is None or not is_main_owned(mapping):
        repair.outcome, repair.next_run = "skipped", "unknown"
        repair.reasons.append("mapping is not on Main")
        return repair
    datatable = session.get(DataTable, mapping.datatable_id)
    repair.name = mapping.name
    repair.live_transaction_id = datatable.live_transaction_id if datatable else None
    repair.updated_at_observed = mapping.updated_at
    repair.branch_runs = sum(1 for run in runs if is_owned_by(run, branch_id))
    main_runs = [run for run in runs if is_main_owned(run)]
    if any(run.status in _ACTIVE for run in main_runs):
        repair.outcome, repair.next_run = "skipped", "unknown"
        repair.reasons.append("a Main run is active; cancel it or wait, then re-plan")
        return repair
    if carried is None:
        repair.reasons.append("the branch has no certified completed run")
        return repair
    repair.carried_run_id = carried.id
    repair.carried_source_transaction_id = carried.source_transaction_id
    if any(r.status == "completed" and r.started_at > carried.started_at for r in main_runs):
        repair.outcome = "history_only"
        repair.next_run = "main_baseline"
        repair.reasons.append("Main already completed its own run after the merge")
        return repair

    certified = True
    if _utc(mapping.updated_at) > merged_at:
        certified = False
        repair.reasons.append("the mapping changed on Main after the merge")
    elif final_content_at is not None and final_content_at <= _utc(carried.started_at):
        completed = _utc(carried.completed_at or carried.started_at)
        values = sorted(v for v in dependency_values if datetime.fromisoformat(v) <= completed)
        if len(values) == 1:
            repair.updated_at_restored = datetime.fromisoformat(values[0])
            repair.updated_at_evidence = "dependent_run_pin"
        else:
            repair.updated_at_restored = final_content_at
            repair.updated_at_evidence = "commit_entry_before_run"
    elif _coverage_matches(session, carried, mapping):
        repair.updated_at_restored = _utc(carried.started_at)
        repair.updated_at_evidence = "coverage_certificate"
    else:
        certified = False
        repair.reasons.append("cannot prove the run used the mapping's current content")
    if carried.schema_fingerprint != mapping.schema_fingerprint:
        certified = False
        repair.reasons.append("schema changed since the carried run")

    # Failed attempts after the carried run, on the branch or on Main since the
    # merge, invalidate it unless they provably wrote nothing.
    for attempt in runs:
        if (
            not (is_main_owned(attempt) or is_owned_by(attempt, branch_id))
            or attempt.started_at < carried.started_at
            or attempt.status not in ("failed", "cancelled")
        ):
            continue
        if attempt_superseded(attempt):
            continue
        written = _output_written(session, attempt, mapping)
        if written:
            repair.unproven_attempts[str(attempt.id)] = written
        else:
            repair.superseded_attempts.append(attempt.id)
    if repair.unproven_attempts:
        certified = False
        repair.reasons.append("a later attempt wrote output; only a full run is correct")
    if certified:
        repair.next_run = (
            "current"
            if carried.source_transaction_id == repair.live_transaction_id
            else "incremental"
        )
    return repair


def apply_repair(session: Session, branch_id: uuid.UUID, repair: MappingRepair) -> dict[str, int]:
    """Write one mapping's repair; the caller commits. Refuses if the state moved."""

    if repair.outcome == "skipped":
        return {}
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"tabular-materialization:mapping:{repair.mapping_id}"},
    )
    active = session.execute(
        text(
            "SELECT 1 FROM tabular_ontology_materialization_runs WHERE mapping_id = :mapping "
            "AND status IN ('queued', 'running', 'stalled') LIMIT 1"
        ),
        {"mapping": repair.mapping_id},
    ).first()
    if active is not None:
        raise RuntimeError(f"mapping {repair.mapping_id} has an active run; re-plan")
    counts: dict[str, int] = dict(
        promote_mapping_run_history(session, branch_id=branch_id, mapping_ids=[repair.mapping_id])
    )
    if repair.next_run in {"current", "incremental"} and repair.updated_at_restored is not None:
        result = cast(
            CursorResult[Any],
            session.execute(
                text(
                    "UPDATE tabular_ontology_mappings SET updated_at = :restored "
                    "WHERE id = :mapping AND updated_at = :observed"
                ),
                {
                    "mapping": repair.mapping_id,
                    "restored": repair.updated_at_restored,
                    "observed": repair.updated_at_observed,
                },
            ),
        )
        if result.rowcount != 1:
            raise RuntimeError(f"mapping {repair.mapping_id} changed since planning; re-plan")
        counts["mapping_updated_at"] = 1
    if repair.next_run in {"current", "incremental"} and repair.superseded_attempts:
        payload = json.dumps(
            {
                "by": "repair_merged_materialization_baselines",
                "at": utcnow().isoformat(),
                "baseline_run_id": str(repair.carried_run_id),
                "evidence": "no contribution, provenance, projected entity or "
                "committed output batch references the attempt",
            }
        )
        result = cast(
            CursorResult[Any],
            session.execute(
                text(
                    "UPDATE tabular_ontology_materialization_runs SET execution_options = "
                    "execution_options || jsonb_build_object(:option, CAST(:payload AS jsonb)) "
                    "WHERE id = ANY(:ids) AND status IN ('failed', 'cancelled')"
                ).bindparams(uuid_array("ids")),
                {
                    "option": SUPERSEDED_ATTEMPT_OPTION,
                    "payload": payload,
                    "ids": repair.superseded_attempts,
                },
            ),
        )
        counts["superseded_attempts"] = int(result.rowcount or 0)
    return counts


__all__ = ["MappingRepair", "apply_repair", "plan_repairs"]
