"""A merged mapping carries its materialization state to Main.

The layered merge promotes a branch-created mapping per change and its output
by membership. Its run history moves with it (``merge_mapping_runs``), so
Main's next run of the mapping starts from the branch's last certified run:
skipped as current while the source is unchanged, incremental after one new
source transaction, and full only when the mapping itself changed.
"""
# ruff: noqa: F811

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    persist_cancelled_resolution_run,
)
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.projection.materialization_semantics import (
    MAPPING_CONTENT_FINGERPRINT_OPTION,
)
from backend.modules.ontology.tabular_mapping.materialization import input_plan, selected_source
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    project_active_mapping_materialization_freshness,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    schedule_property_index_run,
)
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.merged_mapping_state_repair import (
    apply_repair,
    plan_repairs,
)
from backend.tests.integration.branches.branch_merge_helpers import (
    commit_everything,
    commit_kinds,
    raw_label,
)
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _mapping,
    _seed_entity_type,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def _row(key: int) -> dict[str, str]:
    return {
        "account_id": f"acct-{key}",
        "account_name": f"Account {key}",
        "region": "NA",
        "tier": "1",
    }


def _run(
    session: Session,
    project: Project,
    mapping: TabularOntologyMapping,
    table,
    *,
    branch_id: uuid.UUID | None = None,
) -> TabularOntologyMaterializationRun:
    with project_branch_scope(branch_id):
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            mapping_id=mapping.id,
            datatable_id=table.id,
            schema_fingerprint=mapping.schema_fingerprint,
            source_transaction_id=table.live_transaction_id,
            execution_options={
                "relationship_dependency_fingerprint": relationship_dependency_fingerprint(
                    session, mapping=mapping
                )
            },
            status="running",
            actor_id=project.owner_id,
        )
        session.add(run)
        session.flush()
        result = tabular_mapping.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            existing_run=run,
        )
        session.commit()
        session.refresh(result)
    assert result.status == "completed", result.failures
    return result


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"accounts-{uuid.uuid4().hex[:8]}",
        clock_at=project.created_at,
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


@pytest.fixture
def merged(db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, ledger):
    """A branch creates and materializes a mapping over a Main table, then merges."""

    table, commit, _blobs, _opened = ledger
    table.columns = _columns("account_id", "account_name", "region", "tier")
    table.pk_columns = ["account_id"]
    db_session.add(table)
    _seed_entity_type(db_session, project, "account")
    monkeypatch.setattr(selected_source, "_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(selected_source, "_MAX_BYTES", 32 * 1024 * 1024)
    rows = [_row(1), _row(2)]
    source = fake_arrow_open_row_stream_by_table({table.id: rows})
    monkeypatch.setattr(tabular_mapping, "open_row_stream", source)
    monkeypatch.setattr(input_plan, "open_row_stream", source)
    base, _ = commit("snapshot", rows)
    db_session.commit()

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        mapping = _mapping(db_session, table, property_provenance_mode="row")
        mapping.project_branch_id = branch.id
        db_session.add(mapping)
        db_session.commit()
        # The mapping is committed before it runs, as a branch that syncs does.
        commit_kinds(db_session, branch, {"tabular_ontology_mapping"})
    branch_run = _run(db_session, project, mapping, table, branch_id=branch.id)
    with project_branch_scope(branch.id):
        # What the worker does after a completed run: queue its property index.
        pending = branch_run.execution_options.get("property_index_work_pending") or {}
        schedule_property_index_run(
            db_session,
            materialization_run=branch_run,
            rows_total=pending.get("rows_total"),
            scratch_generation=(
                uuid.UUID(pending["generation"]) if pending.get("generation") else None
            ),
        )
        db_session.commit()
        # The refresh asked for a resolution run, which a merge waits for; stop it.
        for resolution in db_session.scalars(select(EntityResolutionRun)).all():
            persist_cancelled_resolution_run(db_session, run=resolution)
        db_session.commit()
        commit_everything(db_session, branch)
    # The branch's materialization authored a resolution contract, which only
    # an actor who could author one may promote.
    merge_run = enqueue_branch_run(
        db_session, branch=branch, action="merge", actor_id=project.owner_id
    )
    claimed = claim_branch_run(db_session, run_id=merge_run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)
    db_session.expire_all()
    return {
        "table": table,
        "mapping": db_session.get(TabularOntologyMapping, mapping.id),
        "branch": branch,
        "branch_run": branch_run,
        "commit": commit,
        "base": base,
        "rows": rows,
        "report": report,
    }


def test_merge_moves_the_mapping_run_history_to_main(db_session: Session, merged) -> None:
    mapping, branch_run = merged["mapping"], merged["branch_run"]
    assert mapping.project_branch_id is None
    # Promotion changes only the owner; the run still post-dates the mapping.
    assert mapping.updated_at <= branch_run.completed_at
    assert raw_label(db_session, "tabular_ontology_materialization_runs", branch_run.id) is None
    index_runs = db_session.scalars(
        select(TabularOntologyPropertyIndexRun).where(
            col(TabularOntologyPropertyIndexRun.mapping_id) == mapping.id
        )
    ).all()
    assert index_runs and all(index_run.project_branch_id is None for index_run in index_runs)
    facts = merged["report"]["entity_facts"]
    assert facts["mapping_materialization_runs"] == 1


def test_unchanged_source_is_current_on_main(db_session: Session, project: Project, merged) -> None:
    mapping, table, branch_run = merged["mapping"], merged["table"], merged["branch_run"]
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.id == branch_run.id
    freshness = project_active_mapping_materialization_freshness(db_session, project=project)
    assert freshness["fresh_mappings"] == 1, freshness["details"]


def test_one_new_source_transaction_is_incremental_on_main(
    db_session: Session, project: Project, merged
) -> None:
    mapping, table, branch_run = merged["mapping"], merged["table"], merged["branch_run"]
    appended = _row(3)
    merged["commit"]("append", [appended], merged["base"])
    merged["rows"].append(appended)
    db_session.commit()
    db_session.refresh(table)

    main_run = _run(db_session, project, mapping, table)

    delta = main_run.execution_options["input_delta"]
    assert delta["baseline_run_id"] == str(branch_run.id)
    assert delta["selection_mode"] == "new_identities"
    assert delta["selected_source_rows"] == 1


def test_mapping_change_after_merge_forces_full(
    db_session: Session, project: Project, merged
) -> None:
    mapping, table = merged["mapping"], merged["table"]
    appended = _row(3)
    merged["commit"]("append", [appended], merged["base"])
    merged["rows"].append(appended)
    mapping.mapping_config = {**mapping.mapping_config, "name_column": "account_id"}
    db_session.add(mapping)
    db_session.commit()
    db_session.refresh(table)

    main_run = _run(db_session, project, mapping, table)

    assert main_run.execution_options["input_delta"] == {
        "selection_mode": "full",
        "reason": "no_certified_baseline",
    }


def _rename(session: Session, mapping: TabularOntologyMapping, branch_run) -> None:
    """A label-only change: ``updated_at`` moves past the branch run, content does not."""
    mapping.name = f"{mapping.name} (renamed)"
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    assert mapping.updated_at > branch_run.completed_at


def test_label_only_change_keeps_the_merged_run_current(
    db_session: Session, project: Project, merged
) -> None:
    mapping, table, branch_run = merged["mapping"], merged["table"], merged["branch_run"]
    _rename(db_session, mapping, branch_run)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.id == branch_run.id


@pytest.mark.parametrize("recorded", [True, False])
def test_label_only_change_stays_incremental_when_the_run_recorded_content(
    db_session: Session, project: Project, merged, recorded: bool
) -> None:
    mapping, table, branch_run = merged["mapping"], merged["table"], merged["branch_run"]
    assert branch_run.execution_options[MAPPING_CONTENT_FINGERPRINT_OPTION]
    if not recorded:
        # A run recorded before content fingerprints existed.
        branch_run = db_session.get(TabularOntologyMaterializationRun, branch_run.id)
        options = dict(branch_run.execution_options)
        del options[MAPPING_CONTENT_FINGERPRINT_OPTION]
        branch_run.execution_options = options
        db_session.add(branch_run)
        db_session.commit()
    _rename(db_session, mapping, branch_run)
    appended = _row(3)
    merged["commit"]("append", [appended], merged["base"])
    merged["rows"].append(appended)
    db_session.commit()
    db_session.refresh(table)

    main_run = _run(db_session, project, mapping, table)

    delta = main_run.execution_options["input_delta"]
    if recorded:
        assert delta["baseline_run_id"] == str(branch_run.id)
        assert delta["selection_mode"] == "new_identities"
        assert delta["selected_source_rows"] == 1
    else:
        assert delta == {"selection_mode": "full", "reason": "no_certified_baseline"}


def _as_merged_before_the_fix(session: Session, merged) -> TabularOntologyMaterializationRun:
    """What a merge before ``merge_mapping_runs`` left, plus one failed Main full run."""

    mapping, branch = merged["mapping"], merged["branch"]
    for table in ("tabular_ontology_materialization_runs", "tabular_ontology_property_index_runs"):
        session.execute(
            text(f"UPDATE {table} SET project_branch_id = :branch WHERE mapping_id = :mapping"),
            {"branch": branch.id, "mapping": mapping.id},
        )
    session.execute(
        text("UPDATE tabular_ontology_mappings SET updated_at = now() WHERE id = :mapping"),
        {"mapping": mapping.id},
    )
    failed = TabularOntologyMaterializationRun(
        tenant_id=mapping.tenant_id,
        project_id=mapping.project_id,
        mapping_id=mapping.id,
        datatable_id=mapping.datatable_id,
        schema_fingerprint=mapping.schema_fingerprint,
        source_transaction_id=merged["table"].live_transaction_id,
        status="failed",
        attempt_count=1,
        error="latest-row reduction exceeded bounded native capacity",
        execution_options={
            "force_rebuild": True,
            "trigger_kind": "scheduled",
            "input_delta": {"selection_mode": "full", "reason": "no_certified_baseline"},
        },
    )
    session.add(failed)
    session.commit()
    session.expire_all()
    return failed


def test_repair_script_carries_the_state_of_a_branch_merged_before_the_fix(
    db_session: Session, project: Project, merged
) -> None:
    mapping, table, branch = merged["mapping"], merged["table"], merged["branch"]
    branch_run_id = merged["branch_run"].id
    failed = _as_merged_before_the_fix(db_session, merged)
    assert (
        project_active_mapping_materialization_freshness(db_session, project=project)[
            "fresh_mappings"
        ]
        == 0
    )

    repairs, copies = plan_repairs(db_session, branch.id)
    db_session.rollback()
    assert copies == []
    (repair,) = repairs
    assert repair.next_run == "current", repair.reasons
    assert repair.carried_run_id == branch_run_id
    assert repair.updated_at_evidence == "commit_entry_before_run"
    assert repair.superseded_attempts == [failed.id]
    assert raw_label(db_session, "tabular_ontology_materialization_runs", branch_run_id) == (
        branch.id
    )

    written = apply_repair(db_session, branch.id, repair)
    db_session.commit()
    db_session.expire_all()
    assert written["mapping_materialization_runs"] == 1
    assert written["superseded_attempts"] == 1

    mapping = db_session.get(TabularOntologyMapping, mapping.id)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.id == branch_run_id
    appended = _row(3)
    merged["commit"]("append", [appended], merged["base"])
    merged["rows"].append(appended)
    db_session.commit()
    db_session.refresh(table)
    main_run = _run(db_session, project, mapping, table)
    assert main_run.execution_options["input_delta"]["baseline_run_id"] == str(branch_run_id)
    assert main_run.execution_options["input_delta"]["selection_mode"] == "new_identities"


def test_repair_script_keeps_an_attempt_that_wrote_output(
    db_session: Session, project: Project, merged
) -> None:
    failed = _as_merged_before_the_fix(db_session, merged)
    db_session.execute(
        text(
            "UPDATE entity_tabular_contributions SET materialization_run_id = :run "
            "WHERE mapping_id = :mapping"
        ),
        {"run": failed.id, "mapping": merged["mapping"].id},
    )
    db_session.commit()

    (repair,), _copies = plan_repairs(db_session, merged["branch"].id)
    db_session.rollback()

    assert repair.next_run == "full"
    assert repair.unproven_attempts == {str(failed.id): ["contributions"]}
    written = apply_repair(db_session, merged["branch"].id, repair)
    db_session.commit()
    assert "mapping_updated_at" not in written and "superseded_attempts" not in written
