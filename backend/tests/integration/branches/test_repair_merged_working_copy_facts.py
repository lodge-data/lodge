"""The repair returns facts an older merge stranded with its working copies.

The layered-merge fixture is merged the way an older release merged, with
the rebase limited to the columns it covered then, so the source facts of the
committed working copies land in the residual branch. The repair must put each
one on its logical Main row, replace a Main row the branch's fact supersedes,
keep a Main row written after the merge, leave an uncommitted copy's facts
behind, and change nothing in a dry run or a re-run.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.project_branches import (
    merge_layered_batches,
    merge_layered_main_rows,
    merge_layered_plan,
    merge_layered_restore,
)
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.merge import complete_branch_run
from backend.scripts.repairs import repair_merged_working_copy_facts as repair
from backend.tests.support.layered_merge_fixture import (
    LayeredMergeFixture,
    build_layered_merge_fixture,
    claim_merge,
    run_merge,
)
from backend.tests.support.layered_merge_rows import WORKING_COPY_SOURCE_FACTS, row_label_key
from backend.tests.support.main_visible_state import main_visible_state
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

#: The rebase as an older release ran it: without the columns of the
#: source facts the fixture writes on working copies.
_ACME_REBASE = tuple(
    fact
    for fact in merge_layered_plan.REBASED_FACTS
    if (fact.table, fact.column)
    not in {(table, column) for table, column, _logical in WORKING_COPY_SOURCE_FACTS.values()}
)


@pytest.fixture
def stranded(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> tuple[LayeredMergeFixture, dict[str, Any]]:
    """The fixture merged with the older rebase; the merge report."""

    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    fixture = build_layered_merge_fixture(db_session, project)
    columns = frozenset((fact.table, fact.column) for fact in _ACME_REBASE)
    with monkeypatch.context() as patch:
        for module in (merge_layered_batches, merge_layered_main_rows, merge_layered_restore):
            patch.setattr(module, "REBASED_FACTS", _ACME_REBASE)
        patch.setattr(merge_layered_batches, "REBASED_COLUMNS", columns)
        run = claim_merge(db_session, fixture)
        report = run_merge(db_session, fixture, run=run)
    complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)
    db_session.commit()
    return fixture, report


def _main_rows(session: Session, fixture: LayeredMergeFixture) -> dict[str, dict[str, Any]]:
    """Main-visible rows by label, for the tables the stranded facts live in."""

    project = fixture.project
    state = main_visible_state(
        session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
    )
    rows: dict[str, dict[str, Any]] = {}
    for table in {table for table, _column, _logical in WORKING_COPY_SOURCE_FACTS.values()}:
        key = row_label_key(table)
        rows.update({row[key]: row for row in state.get(table, [])})
    return rows


def test_the_repair_returns_stranded_facts_to_their_main_rows(
    db_session: Session, stranded: tuple[LayeredMergeFixture, dict[str, Any]], tmp_path: Path
) -> None:
    fixture, report = stranded
    branch_id = fixture.branch.id
    before = _main_rows(db_session, fixture)
    assert not set(WORKING_COPY_SOURCE_FACTS) & set(before), (
        "the old merge kept a working copy's fact"
    )
    assert "main_edit_tabular_row" in before

    out = io.StringIO()
    dry = repair.run_repair(db_session, branch_id, batch_size=1, apply=False, out=out)
    assert _main_rows(db_session, fixture) == before, "a dry run wrote"
    assert dry["totals"]["entity_tabular_contributions.entity_id"]["moved"] == 1

    log_path = tmp_path / "repair.jsonl"
    with log_path.open("w") as log:
        summary = repair.run_repair(
            db_session, branch_id, batch_size=1, apply=True, log=log, out=out
        )
    assert summary["totals"] == dry["totals"]
    after = _main_rows(db_session, fixture)
    for label, (_table, column, logical) in WORKING_COPY_SOURCE_FACTS.items():
        assert after[label][column] == logical, label
    # The branch re-materialized ``row-edit`` before the merge: its row
    # replaces Main's, which is logged in full before it is deleted.
    assert "main_edit_tabular_row" not in after
    logged = [json.loads(line) for line in log_path.read_text().splitlines()]
    replaced = [entry["row"]["row_key"] for entry in logged if entry["kind"] == "replaced_main_row"]
    assert replaced == ["row-edit"]
    # An uncommitted copy's facts stay behind with it.
    residual = report["layered"]["residual_branch_id"]
    left = db_session.execute(
        text(
            "SELECT row_key FROM entity_tabular_contributions WHERE project_branch_id = :residual"
        ),
        {"residual": residual},
    ).scalars()
    assert "row-draft-edit" in set(left)

    again = repair.run_repair(db_session, branch_id, batch_size=1, apply=True, out=out)
    assert again["totals"] == {}


def test_a_main_row_written_after_the_merge_keeps_its_key(
    db_session: Session, stranded: tuple[LayeredMergeFixture, dict[str, Any]], tmp_path: Path
) -> None:
    fixture, _report = stranded
    # A post-merge run rewrote the source row on Main: it is newer than the branch's.
    db_session.execute(
        text(
            "UPDATE entity_tabular_contributions SET updated_at = now() + interval '1 hour' "
            "WHERE id = :row"
        ),
        {
            "row": next(
                key for key, name in fixture.labels.items() if name == "main_edit_tabular_row"
            )
        },
    )
    db_session.commit()

    log_path = tmp_path / "repair.jsonl"
    with log_path.open("w") as log:
        summary = repair.run_repair(
            db_session, fixture.branch.id, batch_size=50, apply=True, log=log, out=io.StringIO()
        )
    assert summary["totals"]["entity_tabular_contributions.entity_id"] == {
        "moved": 0,
        "main_kept": 1,
        "replaced": 0,
    }
    after = _main_rows(db_session, fixture)
    assert "main_edit_tabular_row" in after
    assert "edit_tabular_row" not in after
    logged = [json.loads(line) for line in log_path.read_text().splitlines()]
    tabular = [entry for entry in logged if entry["table"] == "entity_tabular_contributions"]
    # The copied relationship's row has no Main twin and moves; ``row-edit`` stays.
    assert sorted((entry["kind"], entry.get("column")) for entry in tabular) == [
        ("main_kept", None),
        ("moved", "relationship_id"),
    ]
