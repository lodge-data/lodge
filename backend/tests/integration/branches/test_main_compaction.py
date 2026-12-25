"""Main compaction folds a layered member into base without Main ever changing.

Runs the layered merge on the fixture of ``test_layered_merge.py``, then
compacts the member one row per batch and checks, at every batch boundary,
that the Main-visible state is the one the merge produced (I5). After the last
batch the state still equals the current merge's golden, every row is
unlabelled, fingerprints are unchanged (I4), the foreign-target registry
registered nothing, the member's branch history is purged and it is marked
``compacted``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.models.project_branches import ProjectBranchCommit
from backend.models.project_main_members import ProjectMainMember
from backend.models.projects.projects import Project
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.compaction import CompactionUniqueViolation
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.tests.support.layered_goldens import layered_golden
from backend.tests.support.layered_merge_fixture import (
    build_layered_merge_fixture,
    run_layered_merge,
    run_merge,
)
from backend.tests.support.layered_merge_followup import build_followup, named
from backend.tests.support.main_compaction import (
    compact,
    fingerprints_of,
    labelled_fingerprints,
    reset_batch_settings,
)
from backend.tests.support.main_visible_state import main_visible_state
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration

GOLDENS = Path(__file__).parents[2] / "support" / "golden"


class Stop(Exception):
    pass


@pytest.fixture
def triggers(db_session: Session) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)


def _state(session: Session, fixture: Any) -> dict[str, Any]:
    project = fixture.project
    return main_visible_state(
        session, project_id=project.id, tenant_id=project.tenant_id, labels=fixture.labels
    )


def _labelled(session: Session, label: Any) -> dict[str, int]:
    counts = {}
    for table in LAYERED_TABLES:
        count = session.execute(
            text(f"SELECT count(*) FROM {table} WHERE project_branch_id = :label"),
            {"label": label},
        ).scalar_one()
        if count:
            counts[table] = count
    return counts


def _registry(session: Session, branch_id: Any) -> int:
    return session.execute(
        text("SELECT count(*) FROM project_branch_foreign_targets WHERE branch_id = :branch"),
        {"branch": branch_id},
    ).scalar_one()


def test_compaction_keeps_main_identical_at_every_batch_and_ends_as_base(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    run_layered_merge(db_session, fixture)
    member = fixture.branch.id
    before = _state(db_session, fixture)
    labelled = _labelled(db_session, member)
    assert sum(labelled.values()) > 10, labelled
    fingerprints = labelled_fingerprints(db_session, member)
    registry = _registry(db_session, member)
    assert registry
    changes_before = db_session.execute(
        text("SELECT count(*) FROM project_branch_changes WHERE branch_id = :b"), {"b": member}
    ).scalar_one()
    assert changes_before

    boundaries: list[str] = []

    def at_batch(stage: str, progress: Any) -> None:
        # Main-visible state is identical at every batch boundary (I5).
        assert _state(db_session, fixture) == before, stage
        if stage.startswith("relabel_"):
            # A relabel to NULL registers no branch fact on a Main row.
            assert _registry(db_session, member) == registry, stage
        boundaries.append(stage)

    outcome, progress = compact(db_session, member, batch_rows=1, on_batch=at_batch)

    assert outcome == "compacted"
    assert len(boundaries) > sum(labelled.values())
    assert progress.relabelled == sum(labelled.values())
    assert progress.remaining == 0
    assert _labelled(db_session, member) == {}
    after = _state(db_session, fixture)
    assert after == before
    # Equal to the layered merge's golden, whose rows are all unlabelled.
    golden = layered_golden("layered_merge_main_state.json")
    for table in sorted(set(golden) | set(after)):
        assert after.get(table) == golden.get(table), table
    # A row's fingerprint does not depend on its label (I4).
    assert fingerprints_of(db_session, list(fingerprints)) == fingerprints
    # The member's registry entries are branch history: the purge removes them.
    assert _registry(db_session, member) == 0
    db_session.expire_all()
    compacted = db_session.get(ProjectMainMember, member)
    assert compacted.state == "compacted" and compacted.compacted_at is not None
    # Branch history purged; the commit ledger stays as the merge's record.
    assert (
        db_session.execute(
            text("SELECT count(*) FROM project_branch_changes WHERE branch_id = :b"),
            {"b": member},
        ).scalar_one()
        == 0
    )
    assert db_session.exec(
        select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == member)
    ).first()


def test_cancelled_compaction_resumes_from_its_cursors(
    db_session: Session, project: Project, triggers: None
) -> None:
    fixture = build_layered_merge_fixture(db_session, project)
    run_layered_merge(db_session, fixture)
    member = fixture.branch.id
    before = _state(db_session, fixture)
    total = sum(_labelled(db_session, member).values())
    calls = {"count": 0}

    def cancel_after_five() -> None:
        calls["count"] += 1
        if calls["count"] > 5:
            raise Stop

    with pytest.raises(Stop):
        compact(db_session, member, batch_rows=2, checkpoint=cancel_after_five)
    reset_batch_settings(db_session)
    remaining = sum(_labelled(db_session, member).values())
    assert 0 < remaining < total
    assert _state(db_session, fixture) == before
    assert db_session.get(ProjectMainMember, member).state == "member"
    cursors = db_session.execute(
        text(
            "SELECT sum(rows_relabelled) FROM project_main_compaction_cursors WHERE branch_id = :b"
        ),
        {"b": member},
    ).scalar_one()
    assert cursors == total - remaining

    outcome, progress = compact(db_session, member, batch_rows=2)
    assert outcome == "compacted"
    assert progress.relabelled == total
    assert _labelled(db_session, member) == {}
    assert _state(db_session, fixture) == before


def test_a_duplicate_main_key_pauses_compaction_without_changing_main(
    db_session: Session, project: Project, triggers: None
) -> None:
    """Invariant I2: a relabel onto a key Main already holds stops, it does not guess."""

    fixture = build_layered_merge_fixture(db_session, project)
    run_layered_merge(db_session, fixture)
    member = fixture.branch.id
    # A Main row with the member profile's natural key, written past the
    # adoption trigger (as a race or a raw writer could).
    with schema_owner(db_session):
        # Deferred checks of the setup rows run now; ALTER refuses while they wait.
        db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        db_session.execute(text("ALTER TABLE entity_profiles DISABLE TRIGGER USER"))
    db_session.execute(
        text(
            "INSERT INTO entity_profiles SELECT (jsonb_populate_record(NULL::entity_profiles, "
            "to_jsonb(profile) || jsonb_build_object('id', gen_random_uuid(), "
            "'project_branch_id', NULL, 'display_name', 'duplicate'))).* "
            "FROM entity_profiles profile WHERE project_branch_id = :member LIMIT 1"
        ),
        {"member": member},
    )
    with schema_owner(db_session):
        db_session.execute(text("ALTER TABLE entity_profiles ENABLE TRIGGER USER"))
    db_session.commit()
    before = _state(db_session, fixture)
    profiles = _labelled(db_session, member)["entity_profiles"]

    with pytest.raises(CompactionUniqueViolation) as raised:
        compact(db_session, member)
    reset_batch_settings(db_session)

    assert raised.value.table == "entity_profiles"
    # The whole batch rolled back: no profile of the member moved.
    assert _labelled(db_session, member)["entity_profiles"] == profiles
    assert _state(db_session, fixture) == before
    assert db_session.get(ProjectMainMember, member).state == "member"


def test_a_branch_forked_from_member_rows_merges_cleanly_after_compaction(
    db_session: Session, project: Project, triggers: None
) -> None:
    """Fork points recorded against member rows survive their relabel (I4)."""

    fixture = build_layered_merge_fixture(db_session, project)
    run_layered_merge(db_session, fixture)
    followup = build_followup(db_session, fixture)
    outcome, _progress = compact(db_session, fixture.branch.id)
    assert outcome == "compacted"
    run_merge(db_session, followup)
    state = _state(db_session, fixture)
    entities = {row["id"]: row for row in state["entities"]}
    assert "peer" not in entities and entities["new"]["properties"] == {"tier": "followup"}
    golden = layered_golden("layered_merge_followup_state.json")
    for table in sorted(set(golden) | set(state)):
        assert state.get(table) == golden.get(table), table
    assert named(fixture, "new") in {
        row_id
        for row_id in db_session.execute(
            text("SELECT id FROM entities WHERE project_branch_id IS NULL AND project_id = :p"),
            {"p": project.id},
        ).scalars()
    }
