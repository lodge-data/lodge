"""The merge's Main-visible state on the layered-merge fixtures, pinned by goldens.

Each scenario compares the Main-visible (or a branch's visible) state with a
golden (``layered_goldens``); regenerate one with
``LODGE_UPDATE_MAIN_STATE_GOLDEN=1`` only for an intended change of merge
semantics. The foreign-target registry and adoption triggers are installed
first, as production has them.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.merge_run_results import fail_branch_run
from backend.tests.support.layered_goldens import layered_golden
from backend.tests.support.layered_merge_fixture import (
    build_layered_merge_fixture,
    claim_merge,
    run_layered_merge,
    run_merge,
)
from backend.tests.support.layered_merge_followup import build_followup, build_sibling, named
from backend.tests.support.layered_merge_rows import WORKING_COPY_SOURCE_FACTS, row_label_key
from backend.tests.support.main_visible_state import (
    GENERATED,
    branch_visible_state,
    main_visible_state,
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def _assert_equal(state: dict[str, Any], golden: dict[str, Any]) -> None:
    for table in sorted(set(golden) | set(state)):
        assert state.get(table) == golden.get(table), table


@pytest.fixture
def triggers(db_session: Session) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)


def test_merge_main_visible_state_matches_the_golden(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    report = run_layered_merge(db_session, fixture)
    state = main_visible_state(
        db_session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
    )
    assert report["skipped_already_absent"]["count"] == 1
    assert [row["kind"] for row in report["skipped_already_in_main"]] == ["relationship"]
    entities = {row["id"]: row for row in state["entities"]}
    assert set(entities) == {"keep", "edit", "draft_edit", "draft_delete", "new", "peer"}
    assert entities["edit"]["properties"] == {"tier": "gold"}
    assert entities["draft_edit"]["properties"] == {}
    values = {
        (row["entity_id"] or row["relationship_id"], row["property_name"]): row["value_text"]
        for row in state["ontology_property_values"]
    }
    assert values == {
        ("keep", "status"): "main",
        ("keep", "score"): "7",
        ("edit", "status"): "branch",
        ("new", "status"): "new",
        ("works_with", "since"): "2020",
    }
    # A fact written on an untouched Main entity is promoted (D1).
    assert {row["entity_id"] for row in state["entity_profiles"]} == {"edit", "new", "keep"}
    assert {row["property_name"] for row in state["entity_timeseries_property_definitions"]} == {
        "points"
    }
    _assert_equal(state, layered_golden("layered_merge_main_state.json", state))


def _labelled_rows(session: Session, table: str, label: Any, labels: dict[Any, str]) -> set[str]:
    key = row_label_key(table)
    return {
        labels.get(row_id, GENERATED)
        for row_id in session.execute(
            text(f"SELECT {key} FROM {table} WHERE project_branch_id = :label"), {"label": label}
        ).scalars()
    }


def test_member_rows_are_exactly_the_accepted_rows(
    db_session: Session, project: Project, triggers: None
) -> None:
    """Invariant I1: after the flip, every row labelled with the member is Main content."""

    fixture = build_layered_merge_fixture(db_session, project)
    report = run_layered_merge(db_session, fixture)
    residual = report["layered"]["residual_branch_id"]
    golden = layered_golden("layered_merge_main_state.json")
    evicted: set[str] = set()
    for table in LAYERED_TABLES:
        key = row_label_key(table)
        main_rows = {row[key] for row in golden.get(table, [])}
        member = _labelled_rows(db_session, table, fixture.branch.id, fixture.labels)
        assert member <= main_rows, (table, member - main_rows)
        residual_rows = _labelled_rows(db_session, table, residual, fixture.labels)
        assert not residual_rows & main_rows, table
        evicted |= residual_rows
    # Uncommitted work, every working copy and the skipped duplicate; a fact
    # on an untouched Main entity is promoted (D1).
    assert evicted >= {
        "draft",
        "draft_status",
        "draft_lineage",
        "draft_edit@working_copy",
        "edit@working_copy",
        "branch_duplicate",
    }
    assert "keep_profile" not in evicted
    # Source facts follow their copy: a committed copy's into Main, an
    # uncommitted copy's to the residual branch.
    assert "draft_edit_tabular_row" in evicted
    assert "main_partner@working_copy" in evicted
    assert not evicted & set(WORKING_COPY_SOURCE_FACTS)


def test_working_copy_source_facts_land_on_the_main_row(
    db_session: Session, project: Project, triggers: None
) -> None:
    """A committed copy's source facts reach Main on its logical row.

    A merge once evicted the tabular contributions of every copied team
    with the copy, so Main's teams lost the rows that resolve a team id, and
    every later run dropped the relationships that target them.
    """

    fixture = build_layered_merge_fixture(db_session, project)
    run_layered_merge(db_session, fixture)
    state = main_visible_state(
        db_session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
    )
    for label, (table, column, logical) in WORKING_COPY_SOURCE_FACTS.items():
        key = row_label_key(table)
        rows = [row for row in state.get(table, []) if row[key] == label]
        assert len(rows) == 1, (label, table)
        assert rows[0][column] == logical, (label, rows[0][column])
    tabular_rows = {row["id"] for row in state["entity_tabular_contributions"]}
    # The branch re-materialized ``row-edit``: its contribution replaces Main's.
    assert "main_edit_tabular_row" not in tabular_rows
    assert "draft_edit_tabular_row" not in tabular_rows


def test_sibling_branch_reads_the_merged_main(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    sibling = build_sibling(db_session, fixture)
    run_merge(db_session, fixture)
    state = branch_visible_state(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        labels=fixture.labels,
        branch_id=sibling.id,
    )
    assert {row["id"] for row in state["entities"]} >= {"sibling_entity", "new", "keep"}
    _assert_equal(state, layered_golden("layered_merge_sibling_state.json", state))


def test_a_later_branch_merges_over_merged_rows(
    db_session: Session, project: Project, triggers: None
) -> None:
    """Main edits and upserts merged rows; a later branch copies, deletes and adds on them."""

    fixture = build_layered_merge_fixture(db_session, project)
    run_merge(db_session, fixture)
    followup = build_followup(db_session, fixture)
    run_merge(db_session, followup)
    state = main_visible_state(
        db_session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
    )
    entities = {row["id"]: row for row in state["entities"]}
    assert "peer" not in entities and entities["new"]["properties"] == {"tier": "followup"}
    values = {
        (row["entity_id"], row["property_name"]): row["value_text"]
        for row in state["ontology_property_values"]
    }
    assert values[("new", "status")] == "followup"
    assert values[("followup_entity", "status")] == "created"
    scores = sorted(
        row["value_text"]
        for row in state["ontology_property_values"]
        if (row["entity_id"], row["property_name"]) == ("keep", "score")
    )
    # The follow-up branch's score replaces the first branch's: one
    # Main-visible row per key (I2).
    assert scores == ["9"]
    _assert_equal(state, layered_golden("layered_merge_followup_state.json", state))


def _main_contribution_with_the_branch_key(session: Session, fixture: Any) -> None:
    source = named(fixture, "source_table")
    with selected_branch_scope(None):
        fixture.add(
            session,
            "main_colliding_contribution",
            OntologyEntityContribution(
                tenant_id=fixture.project.tenant_id,
                project_id=fixture.project.id,
                source_asset_kind="datatable",
                source_asset_id=source,
                contribution_key="row-1",
                extractor_id="fixture",
                entity_type="player",
                entity_name="main_keep",
                canonical_entity_id=named(fixture, "keep"),
            ),
        )
        session.commit()


def test_a_natural_key_main_already_holds_refuses_the_merge(
    db_session: Session, project: Project, triggers: None
) -> None:
    """A branch-created contribution whose key Main already holds.

    The merge refuses before the flip instead of leaving two Main-visible rows,
    and hands the branch back.
    """

    fixture = build_layered_merge_fixture(db_session, project)
    _main_contribution_with_the_branch_key(db_session, fixture)
    before = main_visible_state(
        db_session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
    )
    run = claim_merge(db_session, fixture)
    with pytest.raises(ValueError, match="share the key"):
        run_merge(db_session, fixture, run=run)
    db_session.rollback()
    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="refused")
    db_session.expire_all()
    assert db_session.get(ProjectBranch, fixture.branch.id).status == "active"
    after = main_visible_state(
        db_session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
    )
    assert after == before


def test_a_merge_leaves_uncommitted_work_out_only_when_asked_for_its_exact_count(
    db_session: Session, project: Project, triggers: None
) -> None:
    """Like git, a merge carries commits only and shows what it would leave out.

    A merge used to promote the commit and silently move the rest of the branch
    to a hidden residual branch: one project merged commit 1 of 6 and Main
    lost 33,181 uncommitted changes, every relationship among them.
    """

    fixture = build_layered_merge_fixture(db_session, project)

    with selected_branch_scope(fixture.branch.id):
        with pytest.raises(ValueError, match="pass leave_uncommitted=3"):
            enqueue_branch_run(db_session, branch=fixture.branch, action="merge", actor_id=None)
        db_session.rollback()
        with pytest.raises(ValueError, match="not committed"):
            enqueue_branch_run(
                db_session,
                branch=fixture.branch,
                action="merge",
                actor_id=None,
                leave_uncommitted=2,
            )
        db_session.rollback()
    report = run_layered_merge(db_session, fixture)

    assert report["leave_uncommitted"] == 3
    assert report["left_out"]["changes"] == 3


def test_merge_commit_only_keeps_an_archived_entity_draft_recoverable(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    with selected_branch_scope(None):
        main = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="player",
            canonical_name="Player to retain",
        )
        db_session.add(main)
        db_session.commit()
        main_id = main.id

    with selected_branch_scope(fixture.branch.id):
        draft = ensure_working_copy(
            db_session, main, resource_kind="entity", display_name=main.canonical_name
        )
        draft.archived_at = utcnow()
        db_session.add(draft)
        db_session.commit()
        draft_id = draft.id

    report = run_layered_merge(db_session, fixture)
    assert report["leave_uncommitted"] == report["left_out"]["changes"] == 4
    residual = uuid.UUID(report["membership"]["residual_branch_id"])
    with selected_branch_scope(None):
        original = db_session.get(Entity, main_id)
        assert original is not None and original.archived_at is None
        assert db_session.get(Entity, draft_id) is None
    with selected_branch_scope(residual):
        retained = db_session.get(Entity, draft_id)
        assert retained is not None and retained.archived_at is not None
        assert retained.project_branch_id == residual
