"""What a layered merge checks before it plans, and again at the flip.

- Ledger parity: a branch entity written without a ledger row would become Main
  unreviewed, so the merge refuses with the row as an example.
- Registry backfill: a branch that wrote before the registry triggers is
  backfilled by the merge itself, resumably; without it Main keeps the twins
  and duplicate evidence the branch's facts on Main rows replace (D1).
- Flip re-check: a Main edit made after readiness under a copy-on-write edit
  fails the flip and hands the branch back; a row version bump that changes
  no content does not.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from sqlalchemy import insert, text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.project_branches import merge_layered_readiness
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.merge_layered_plan import STAGES
from backend.modules.project_branches.merge_layered_readiness import readiness_watermark
from backend.modules.project_branches.merge_layered_recheck import FlipDiverged, flip_span
from backend.modules.project_branches.merge_run_results import fail_branch_run
from backend.tests.integration.branches.test_layered_merge_batches import _branch_rows
from backend.tests.support.layered_goldens import layered_golden
from backend.tests.support.layered_merge_fixture import (
    build_layered_merge_fixture,
    claim_merge,
    run_merge,
)
from backend.tests.support.layered_merge_foreign import (
    MAIN_ON_KEEP,
    add_foreign_facts,
    rows_on_keep,
)
from backend.tests.support.layered_merge_rows import entity_row
from backend.tests.support.main_visible_state import main_visible_state
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

GOLDEN = "layered_merge_main_state.json"


class _Stopped(Exception):
    pass


@pytest.fixture
def world(db_session: Session, project: Project) -> Any:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    fixture = build_layered_merge_fixture(db_session, project)

    def state() -> dict[str, Any]:
        return main_visible_state(
            db_session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
        )

    return fixture, state


def _assert_golden(state: dict[str, Any]) -> None:
    golden = layered_golden(GOLDEN)
    for table in sorted(set(golden) | set(state)):
        assert state.get(table) == golden.get(table), table


def _named(fixture: Any, name: str) -> uuid.UUID:
    return next(row_id for row_id, label in fixture.labels.items() if label == name)


def _check(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(check for check in report["checks"]["checks"] if check["name"] == name)


def test_ledger_parity_passes_on_a_fully_recorded_branch(db_session: Session, world: Any) -> None:
    fixture, state = world
    report = run_merge(db_session, fixture)
    assert _check(report, "ledger_parity")["status"] == "passed"
    _assert_golden(state())


def test_a_branch_row_without_a_ledger_row_blocks_the_merge(
    db_session: Session, project: Project, world: Any
) -> None:
    fixture, state = world
    before = state()
    row = entity_row(fixture, "unrecorded", project_branch_id=fixture.branch.id)
    stray = row.id
    # A Core insert: no ORM flush, so no ledger row, as a raw-SQL writer would.
    db_session.execute(
        insert(Entity.__table__).values(
            {column.name: getattr(row, column.name) for column in Entity.__table__.c}
        )
    )
    db_session.commit()
    run = claim_merge(db_session, fixture)
    with pytest.raises(ValueError, match="ledger_parity"):
        run_merge(db_session, fixture, run=run)
    db_session.rollback()
    db_session.refresh(run)
    parity = next(c for c in run.report["checks"]["checks"] if c["name"] == "ledger_parity")
    assert parity["status"] == "failed"
    assert parity["count"] == 1
    assert parity["examples"] == [f"entity: unrecorded ({stray})"]
    assert "layered" not in run.report
    assert state() == before


def _forget_registry(db_session: Session, branch: ProjectBranch) -> None:
    """The branch as one that wrote before the registry triggers existed."""

    db_session.execute(
        text("DELETE FROM project_branch_foreign_targets WHERE branch_id = :branch"),
        {"branch": branch.id},
    )
    db_session.execute(
        text("UPDATE project_branches SET foreign_targets_registered_at = NULL WHERE id = :branch"),
        {"branch": branch.id},
    )
    db_session.commit()
    db_session.expire_all()


def test_an_unregistered_branch_is_backfilled_before_it_plans(
    db_session: Session, world: Any, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture, state = world
    add_foreign_facts(db_session, fixture, admin_user.id)
    _forget_registry(db_session, fixture.branch)
    monkeypatch.setattr(merge_layered_readiness, "BACKFILL_BATCH_SIZE", 1)
    run = claim_merge(db_session, fixture)
    calls = 0

    def stop_in_backfill() -> None:
        nonlocal calls
        calls += 1
        if calls == 4:
            raise _Stopped("worker died during the backfill")

    with pytest.raises(_Stopped):
        run_merge(db_session, fixture, run=run, checkpoint=stop_in_backfill)
    db_session.rollback()
    db_session.refresh(run)
    progress = run.report[merge_layered_readiness.BACKFILL_KEY]
    assert progress["kind"] == "entity" and progress["after"] and not progress.get("done")

    report = run_merge(db_session, fixture, run=run)
    assert report[merge_layered_readiness.BACKFILL_KEY]["done"] is True
    assert report[merge_layered_readiness.BACKFILL_KEY]["registered"] > 0
    assert db_session.get(ProjectBranch, fixture.branch.id).foreign_targets_registered_at
    # The registry finds Main's twins and duplicate evidence (D1).
    assert rows_on_keep(state()) == MAIN_ON_KEEP


def test_without_the_backfill_main_would_differ(
    db_session: Session, world: Any, admin_user: User
) -> None:
    """The check above is not vacuous: an incomplete registry changes Main."""

    fixture, state = world
    add_foreign_facts(db_session, fixture, admin_user.id)
    _forget_registry(db_session, fixture.branch)
    db_session.execute(
        text("UPDATE project_branches SET foreign_targets_registered_at = now() WHERE id = :id"),
        {"id": fixture.branch.id},
    )
    db_session.commit()
    run_merge(db_session, fixture)
    on_keep = rows_on_keep(state())
    assert on_keep != MAIN_ON_KEEP
    # Main's twin and the duplicate evidence would stay visible beside the branch's.
    assert "main_keep_embedding" in on_keep["entity_embeddings"]
    assert "keep_claim_same" in on_keep["entity_identifier_claims"]


def _edit_main_after_readiness(db_session: Session, run: Any, sql: str, params: Any) -> Any:
    edited = False

    def checkpoint() -> None:
        nonlocal edited
        layered = (run.report or {}).get("layered")
        if not edited and layered and len(layered["done"]) == len(STAGES):
            # Every pre-flip batch is committed; the flip is next.
            db_session.execute(text(sql), params)
            db_session.commit()
            edited = True

    return checkpoint


def test_a_main_edit_after_readiness_fails_the_flip_and_hands_the_branch_back(
    db_session: Session, project: Project, world: Any
) -> None:
    fixture, state = world
    edit = _named(fixture, "edit")
    before_rows = _branch_rows(db_session, project)
    run = claim_merge(db_session, fixture)
    checkpoint = _edit_main_after_readiness(
        db_session,
        run,
        'UPDATE entities SET properties = \'{"tier": "main-late"}\' WHERE id = :id',
        {"id": edit},
    )
    with pytest.raises(FlipDiverged):
        run_merge(db_session, fixture, run=run, checkpoint=checkpoint)
    db_session.rollback()
    db_session.refresh(run)
    recheck = run.report["flip_recheck"]
    assert recheck["count"] == 1
    [conflict] = recheck["conflicts"]
    assert fixture.labels[uuid.UUID(conflict["resource_id"])] == "edit@working_copy"
    assert conflict["reason"] == "main_diverged"

    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message=str(recheck))
    db_session.expire_all()
    assert db_session.get(ProjectBranch, fixture.branch.id).status == "active"
    after_rows = _branch_rows(db_session, project)
    main_edit = [row for row in after_rows["entities"] if json.loads(row)["id"] == str(edit)]
    assert json.loads(main_edit[0])["properties"] == {"tier": "main-late"}
    for table in before_rows:
        if table == "entities":
            continue
        assert after_rows[table] == before_rows[table], table
    assert [r for r in after_rows["entities"] if r not in main_edit] == [
        r for r in before_rows["entities"] if json.loads(r)["id"] != str(edit)
    ]


def test_a_version_bump_without_a_content_change_does_not_fail_the_flip(
    db_session: Session, world: Any
) -> None:
    fixture, state = world
    run = claim_merge(db_session, fixture)
    checkpoint = _edit_main_after_readiness(
        db_session,
        run,
        "UPDATE entities SET updated_at = now() WHERE id = :id",
        {"id": _named(fixture, "edit")},
    )
    report = run_merge(db_session, fixture, run=run, checkpoint=checkpoint)
    assert "flip_recheck" not in report
    _assert_golden(state())


def test_the_watermark_separates_row_versions_written_after_readiness(engine: Any) -> None:
    """``age(xmin) > span`` holds exactly for row versions older than the watermark.

    Real transactions on their own connection: the test session's single
    outer transaction would put every row after any watermark. The watermark
    is the transaction after the one that wrote the rows, rather than
    ``readiness_watermark``, whose snapshot xmin any writer elsewhere in the
    cluster can hold back (which only widens the re-check).
    """

    with engine.connect() as connection:
        session = Session(bind=connection)
        session.execute(text("CREATE TEMP TABLE watermark_probe (id int PRIMARY KEY, v text)"))
        writer = int(
            session.execute(text("SELECT pg_current_xact_id()::text::bigint")).scalar_one()
        )
        session.execute(text("INSERT INTO watermark_probe VALUES (1, 'a'), (2, 'b'), (3, 'c')"))
        session.commit()
        assert 0 < readiness_watermark(session) <= writer + 1
        session.commit()
        session.execute(text("UPDATE watermark_probe SET v = 'changed' WHERE id = 2"))
        session.commit()
        session.execute(text("UPDATE watermark_probe SET v = v WHERE id = 3"))
        session.commit()
        span = flip_span(session, writer + 1)
        seen = session.scalars(
            text("SELECT id FROM watermark_probe WHERE age(xmin) > :span ORDER BY id"),
            {"span": span},
        ).all()
        session.rollback()
        session.close()
    assert seen == [1]
