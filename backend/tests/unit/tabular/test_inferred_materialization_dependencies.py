"""Inferred relationship dependencies participate in real enqueue and admission."""

import pytest
from sqlmodel import Session

from backend.core.runtime import Claimed
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.async_runs import (
    BLOCKED_DEPENDENCY_ADMISSION,
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping.writer_admission import BLOCKED_UPSTREAM_PENDING
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping


def _enqueue(session, project, table, mapping, **kwargs):
    return enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        **kwargs,
    )


def _complete(session, run):
    run.status = "completed"
    run.stage = "completed"
    run.completed_at = utcnow()
    session.add(run)
    session.commit()


def _link(session, source, target):
    source.mapping_config = {
        **source.mapping_config,
        "relationship_mappings": [
            {
                "relationship_type": "plays_for",
                "target_datatable_id": str(target.datatable_id),
                "target_entity_type": target.mapping_config["entity_type"],
                "target_identity_columns": target.mapping_config["identity_columns"],
                "target_id_column": "team_identity_key",
            }
        ],
    }
    session.add(source)
    session.commit()


@pytest.mark.parametrize(
    "change, invalidates",
    [
        ("new_run", True),
        ("replacement", True),
        ("missing_present", True),
        ("present_missing", True),
        ("incompatible_type", False),
        ("incompatible_identity", False),
    ],
)
def test_enqueue_rechecks_inferred_target_generation(
    db_session: Session, project: Project, change: str, invalidates: bool
):
    target_table, target = _table_and_mapping(db_session, project)
    source_table, source = _table_and_mapping(db_session, project)
    _link(db_session, source, target)
    if change == "missing_present":
        target.status = "retired"
        db_session.add(target)
        db_session.commit()
    else:
        _complete(db_session, _enqueue(db_session, project, target_table, target))
    source_run = _enqueue(db_session, project, source_table, source)
    _complete(db_session, source_run)
    assert _enqueue(db_session, project, source_table, source).id == source_run.id
    if change == "new_run":
        _complete(
            db_session, _enqueue(db_session, project, target_table, target, force_rebuild=True)
        )
    elif change in {"missing_present", "present_missing"}:
        target.status = "active" if change == "missing_present" else "retired"
        db_session.add(target)
        db_session.commit()
    else:
        config = dict(target.mapping_config)
        if change == "incompatible_type":
            config["entity_type"] = "different_type"
        elif change == "incompatible_identity":
            config["identity_columns"] = ["different_id"]
        db_session.add(
            TabularOntologyMapping(
                project_id=project.id,
                tenant_id=project.tenant_id,
                datatable_id=target_table.id,
                name="Replacement",
                version=target.version + 1,
                status="active",
                schema_fingerprint="replacement",
                mapping_config=config,
            )
        )
        db_session.commit()
    result = _enqueue(db_session, project, source_table, source)
    assert (result.id != source_run.id) is invalidates
    assert result.status == ("queued" if invalidates else "completed")


@pytest.mark.parametrize("source_first", [False, True])
def test_claim_serializes_inferred_dependencies_both_directions(
    db_session: Session, project: Project, source_first: bool, monkeypatch: pytest.MonkeyPatch
):
    from backend.config import settings

    monkeypatch.setattr(settings, "materialization_project_admission_concurrency", 3)
    target_table, target = _table_and_mapping(db_session, project)
    source_table, source = _table_and_mapping(db_session, project)
    unrelated_table, unrelated = _table_and_mapping(db_session, project)
    _link(db_session, source, target)
    target_run = _enqueue(db_session, project, target_table, target)
    source_run = _enqueue(db_session, project, source_table, source)
    unrelated_run = _enqueue(db_session, project, unrelated_table, unrelated)
    db_session.commit()
    if source_first:
        # The source resolves its links against the target's entities, so it
        # waits for the target's queued run instead of failing its preflight.
        assert not isinstance(claim_materialization_run(db_session, run_id=source_run.id), Claimed)
        db_session.refresh(source_run)
        assert source_run.blocked_reason == BLOCKED_UPSTREAM_PENDING
    assert isinstance(claim_materialization_run(db_session, run_id=target_run.id), Claimed)
    assert not isinstance(claim_materialization_run(db_session, run_id=source_run.id), Claimed)
    db_session.refresh(source_run)
    assert source_run.blocked_reason == BLOCKED_DEPENDENCY_ADMISSION
    assert isinstance(claim_materialization_run(db_session, run_id=unrelated_run.id), Claimed)


def test_branch_source_tracks_inherited_main_target(db_session: Session, project: Project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    target_table, target = _table_and_mapping(db_session, project)
    _complete(db_session, _enqueue(db_session, project, target_table, target))
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Dependent branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        source_table, source = _table_and_mapping(db_session, project)
        _link(db_session, source, target)
        source_run = _enqueue(db_session, project, source_table, source)
        _complete(db_session, source_run)
        assert source.project_branch_id == branch.id
        fingerprint = source_run.execution_options["relationship_dependency_fingerprint"]
        assert fingerprint[0]["mapping_schema_fingerprint"] == target.schema_fingerprint
        assert _enqueue(db_session, project, source_table, source).id == source_run.id
        db_session.commit()
    _complete(db_session, _enqueue(db_session, project, target_table, target, force_rebuild=True))
    with selected_branch_scope(branch.id):
        assert _enqueue(db_session, project, source_table, source).id != source_run.id


def test_main_enqueue_ignores_newer_foreign_branch_target(db_session: Session, project: Project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    target_table, target = _table_and_mapping(db_session, project)
    source_table, source = _table_and_mapping(db_session, project)
    _link(db_session, source, target)
    source_run = _enqueue(db_session, project, source_table, source)
    _complete(db_session, source_run)
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Independent branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        db_session.add(
            TabularOntologyMapping(
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=branch.id,
                datatable_id=target_table.id,
                name="Other target",
                version=100,
                status="active",
                schema_fingerprint="other",
                mapping_config=target.mapping_config,
            )
        )
        db_session.commit()
    assert _enqueue(db_session, project, source_table, source).id == source_run.id


def test_inherited_source_uses_execution_branch_target(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
):
    from backend.config import settings
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    monkeypatch.setattr(settings, "materialization_project_admission_concurrency", 3)
    target_table, target = _table_and_mapping(db_session, project)
    source_table, source = _table_and_mapping(db_session, project)
    _link(db_session, source, target)
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Inherited source",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        branch_target = TabularOntologyMapping(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch.id,
            datatable_id=target_table.id,
            name="Branch target",
            version=100,
            status="active",
            schema_fingerprint="branch-target",
            mapping_config=target.mapping_config,
        )
        db_session.add(branch_target)
        db_session.commit()
        target_run = _enqueue(db_session, project, target_table, branch_target)
        source_run = _enqueue(db_session, project, source_table, source)
        assert source.project_branch_id is None
        assert source_run.project_branch_id == branch.id
        fingerprint = source_run.execution_options["relationship_dependency_fingerprint"]
        assert fingerprint[0]["mapping_id"] == str(branch_target.id)
        assert fingerprint[0]["mapping_schema_fingerprint"] == "branch-target"
        assert isinstance(claim_materialization_run(db_session, run_id=target_run.id), Claimed)
        assert not isinstance(claim_materialization_run(db_session, run_id=source_run.id), Claimed)
        db_session.refresh(source_run)
        assert source_run.blocked_reason == BLOCKED_DEPENDENCY_ADMISSION


def test_successful_claim_records_actual_dependency_generation(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
):
    from backend.config import settings

    monkeypatch.setattr(settings, "materialization_project_admission_concurrency", 3)
    target_table, target = _table_and_mapping(db_session, project)
    source_table, source = _table_and_mapping(db_session, project)
    _link(db_session, source, target)
    target_run = _enqueue(db_session, project, target_table, target)
    assert isinstance(claim_materialization_run(db_session, run_id=target_run.id), Claimed)
    source_run = _enqueue(db_session, project, source_table, source)
    original_options = dict(source_run.execution_options)
    assert not isinstance(claim_materialization_run(db_session, run_id=source_run.id), Claimed)
    db_session.refresh(source_run)
    assert source_run.execution_options == original_options
    _complete(db_session, target_run)
    assert isinstance(claim_materialization_run(db_session, run_id=source_run.id), Claimed)
    fingerprint = source_run.execution_options["relationship_dependency_fingerprint"]
    assert fingerprint[0]["latest_run_status"] == "completed"
    assert (
        source_run.execution_options["include_inferred_relationships"]
        == original_options["include_inferred_relationships"]
    )
    _complete(db_session, source_run)
    assert _enqueue(db_session, project, source_table, source).id == source_run.id


def test_self_target_does_not_invalidate_its_own_completed_run(
    db_session: Session, project: Project
):
    table, mapping = _table_and_mapping(db_session, project)
    _link(db_session, mapping, mapping)
    run = _enqueue(db_session, project, table, mapping)
    assert isinstance(claim_materialization_run(db_session, run_id=run.id), Claimed)
    assert "relationship_dependency_fingerprint" not in run.execution_options
    _complete(db_session, run)
    assert _enqueue(db_session, project, table, mapping).id == run.id


def test_foreign_branch_run_on_same_target_does_not_invalidate_main(
    db_session: Session, project: Project
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    target_table, target = _table_and_mapping(db_session, project)
    source_table, source = _table_and_mapping(db_session, project)
    _link(db_session, source, target)
    _complete(db_session, _enqueue(db_session, project, target_table, target))
    source_run = _enqueue(db_session, project, source_table, source)
    _complete(db_session, source_run)
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Other target run",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        foreign_run = _enqueue(db_session, project, target_table, target, force_rebuild=True)
        _complete(db_session, foreign_run)
        assert foreign_run.project_branch_id == branch.id
    assert _enqueue(db_session, project, source_table, source).id == source_run.id


@pytest.mark.parametrize("target_changed", [False, True])
def test_claim_invalidates_prefix_only_when_dependency_changed(
    db_session: Session, project: Project, target_changed: bool
):
    from backend.models.tables.tabular_ontology import TabularMaterializationRunCursor

    target_table, target = _table_and_mapping(db_session, project)
    source_table, source = _table_and_mapping(db_session, project)
    _link(db_session, source, target)
    _complete(db_session, _enqueue(db_session, project, target_table, target))
    source_run = _enqueue(db_session, project, source_table, source)
    cursor = TabularMaterializationRunCursor(
        run_id=source_run.id,
        rows_committed=200,
        stream_fingerprint="original",
        head_row_keys_checksum="head",
    )
    db_session.add(cursor)
    db_session.commit()
    if target_changed:
        _complete(
            db_session, _enqueue(db_session, project, target_table, target, force_rebuild=True)
        )
    assert isinstance(claim_materialization_run(db_session, run_id=source_run.id), Claimed)
    db_session.refresh(cursor)
    assert cursor.stream_fingerprint == ("" if target_changed else "original")
    assert cursor.rows_committed == 200
