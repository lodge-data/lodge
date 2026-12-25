"""Stored readiness re-checked by delta gives the full check's verdict.

Random sequences of branch work (creates, copy-on-write edits, tombstones,
commits) interleaved with Main work (edits, new and removed relationships and
entities) are checked after every step twice: by the full check, and by
``stored_branch_checks``, which re-evaluates only what changed since the last
passing verdict it stored. Both must agree on readiness, every check's status,
count and auto-skipped count, and the conflict set.
"""

from __future__ import annotations

import random
import re
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_checks import branch_checks_with_conflicts
from backend.modules.project_branches.branch_conflicts import BranchConflict
from backend.modules.project_branches.branch_revert_inline import revert_committed_changes
from backend.modules.project_branches.branches import commit_staged_changes, stage_changes
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_branch_deletion,
    record_working_copy_change,
)
from backend.modules.project_branches.readiness_store import (
    install_readiness_log_triggers,
    stored_branch_checks,
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def _verdict(report: dict[str, Any], conflicts: list[BranchConflict]) -> dict[str, Any]:
    def count(check: dict[str, Any]) -> int:
        if check.get("count"):
            return int(check["count"])
        if check["status"] == "failed" and (match := re.match(r"\d+", check["detail"])):
            return int(match.group(0))
        return 0

    return {
        "ready": report["ready"],
        "committed_count": report["committed_count"],
        "checks": {
            check["name"]: (check["status"], count(check), check.get("auto_skippable") or 0)
            for check in report["checks"]
        },
        "conflicts": sorted(
            (item.resource_kind, str(item.resource_id), item.reason) for item in conflicts
        ),
    }


class _World:
    def __init__(self, session: Session, project: Project, rng: random.Random) -> None:
        self.session, self.project, self.rng = session, project, rng
        self.branch = ProjectBranch(
            tenant_id=project.tenant_id, project_id=project.id, name=f"p8-{uuid.uuid4().hex[:8]}"
        )
        session.add(self.branch)
        session.commit()
        self.main = [self._entity(f"main_{n}") for n in range(6)]
        for _ in range(4):
            source, target = rng.sample(self.main, 2)
            session.add(self._relationship(source.id, target.id, rng.choice(["knows", "near"])))
        session.commit()
        self.created: list[Entity] = []
        self.incremental = 0
        self.ready = 0

    def _entity(self, name: str, branch: bool = False, evidence: bool = True) -> Entity:
        row = Entity(
            tenant_id=self.project.tenant_id,
            project_id=self.project.id,
            entity_type="player",
            canonical_name=name,
            aliases=[],
            properties={},
            source_locator={"url": f"https://example.test/{name}"} if evidence else {},
            project_branch_id=self.branch.id if branch else None,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def _relationship(
        self, source: uuid.UUID, target: uuid.UUID, kind: str, branch: bool = False
    ) -> EntityRelationship:
        return EntityRelationship(
            tenant_id=self.project.tenant_id,
            project_id=self.project.id,
            from_entity_id=source,
            to_entity_id=target,
            relationship_type=kind,
            properties={},
            source_locator={"url": f"https://example.test/{kind}"},
            project_branch_id=self.branch.id if branch else None,
        )

    def _live_main(self) -> list[Entity]:
        return list(
            self.session.exec(
                select(Entity).where(
                    Entity.project_id == self.project.id, Entity.project_branch_id.is_(None)
                )
            ).all()
        )

    def _main_relationships(self) -> list[EntityRelationship]:
        return list(
            self.session.exec(
                select(EntityRelationship).where(
                    EntityRelationship.project_id == self.project.id,
                    EntityRelationship.project_branch_id.is_(None),
                )
            ).all()
        )

    def _unreferenced(self, rows: list[Entity]) -> list[Entity]:
        used = {
            endpoint
            for relationship in self.session.exec(
                select(EntityRelationship)
                .where(EntityRelationship.project_id == self.project.id)
                .execution_options(include_all_project_branches=True)
            ).all()
            for endpoint in (relationship.from_entity_id, relationship.to_entity_id)
        }
        return [row for row in rows if row.id not in used]

    def step(self) -> str:
        session, rng = self.session, self.rng
        op = rng.choice(
            [
                "create",
                "create",
                "relate",
                "relate",
                "edit_main_in_branch",
                "delete_main_in_branch",
                "edit_created",
                "main_edit",
                "main_relate",
                "main_unrelate",
                "main_delete",
                "commit",
                "commit",
            ]
        )
        main = self._live_main()
        if op == "main_edit" and main:
            # Mostly rows the branch has not copied: a diverged copy blocks
            # every later verdict, and passing verdicts are what get stored.
            copied = set(
                session.exec(
                    select(ProjectBranchChange.logical_resource_id).where(
                        ProjectBranchChange.branch_id == self.branch.id
                    )
                ).all()
            )
            untouched = [row for row in main if row.id not in copied]
            row = rng.choice(untouched if untouched and rng.random() < 0.85 else main)
            row.properties = {"tier": rng.randint(0, 9)}
            session.add(row)
        elif op == "main_relate" and len(main) >= 2:
            source, target = rng.sample(main, 2)
            session.add(self._relationship(source.id, target.id, rng.choice(["knows", "near"])))
        elif op == "main_unrelate" and (relationships := self._main_relationships()):
            session.delete(rng.choice(relationships))
        elif op == "main_delete" and (free := self._unreferenced(main)):
            session.delete(rng.choice(free))
        elif op in {
            "create",
            "relate",
            "edit_main_in_branch",
            "delete_main_in_branch",
            "edit_created",
            "commit",
        }:
            with selected_branch_scope(self.branch.id):
                self._branch_step(op, main)
        session.commit()
        return op

    def _branch_step(self, op: str, main: list[Entity]) -> None:
        session, rng = self.session, self.rng
        if op == "create":
            self.created.append(
                self._entity(f"new_{len(self.created)}", branch=True, evidence=rng.random() > 0.05)
            )
        elif op == "relate":
            pool = [row.id for row in main] + [row.id for row in self.created]
            if len(pool) >= 2:
                source, target = rng.sample(pool, 2)
                session.add(
                    self._relationship(source, target, rng.choice(["knows", "near"]), branch=True)
                )
                session.flush()
        elif op == "edit_main_in_branch" and main:
            row = rng.choice(main)
            copy = ensure_working_copy(session, row, resource_kind="entity", display_name="edit")
            copy.properties = {"branch": rng.randint(0, 9)}
            session.add(copy)
            record_working_copy_change(session, copy, resource_kind="entity", display_name="edit")
        elif op == "delete_main_in_branch" and (free := self._unreferenced(main)):
            record_branch_deletion(
                session, rng.choice(free), resource_kind="entity", display_name="gone"
            )
        elif op == "edit_created" and self.created:
            row = rng.choice(self.created)
            if session.get(Entity, row.id) is not None:
                row.properties = {"v": rng.randint(0, 9)}
                session.add(row)
        elif op == "commit":
            changes = session.exec(
                select(ProjectBranchChange).where(ProjectBranchChange.branch_id == self.branch.id)
            ).all()
            if changes:
                stage_changes(
                    session, branch=self.branch, changes=changes, staged=True, actor_id=None
                )
                commit_staged_changes(session, branch=self.branch, actor_id=None, message="Work")
        session.flush()

    def compare(self) -> None:
        full = branch_checks_with_conflicts(
            self.session, self.branch, include_absent_deletion_conflicts=False
        )
        stored = stored_branch_checks(
            self.session,
            self.branch,
            full_check=branch_checks_with_conflicts,
            include_absent_deletion_conflicts=False,
        )
        self.session.commit()
        if stored[0].get("readiness", {}).get("mode") == "incremental":
            self.incremental += 1
        self.ready += bool(full[0]["ready"])
        assert _verdict(*stored) == _verdict(*full)


@pytest.mark.parametrize("seed", range(10))
def test_incremental_readiness_matches_the_full_check(
    db_session: Session, project: Project, seed: int
) -> None:
    with schema_owner(db_session):
        install_readiness_log_triggers(db_session)
    world = _World(db_session, project, random.Random(seed))
    ops = []
    for _ in range(60):
        ops.append(world.step())
        try:
            world.compare()
        except AssertionError as error:
            raise AssertionError(f"seed {seed} after {ops}") from error
    # Once a verdict passed, it was stored and the later ones re-checked by delta.
    assert world.incremental > 0 or world.ready <= 1, ops


def _commit_all(world: _World) -> None:
    with selected_branch_scope(world.branch.id):
        world._branch_step("commit", [])
    world.session.commit()


def test_a_main_duplicate_of_a_committed_relationship_is_found_by_delta(
    db_session: Session, project: Project
) -> None:
    with schema_owner(db_session):
        install_readiness_log_triggers(db_session)
    world = _World(db_session, project, random.Random(0))
    source, target = world.main[0], world.main[1]
    with selected_branch_scope(world.branch.id):
        db_session.add(world._relationship(source.id, target.id, "mentors", branch=True))
        db_session.flush()
    db_session.commit()
    _commit_all(world)
    world.compare()
    db_session.add(world._relationship(source.id, target.id, "mentors"))
    db_session.commit()
    world.compare()
    assert world.incremental == 1
    report, conflicts = stored_branch_checks(
        db_session,
        world.branch,
        full_check=branch_checks_with_conflicts,
        include_absent_deletion_conflicts=False,
    )
    assert [conflict.reason for conflict in conflicts] == ["already_in_main"]


def test_an_excluded_relationship_reopens_its_tombstones_dependency(
    db_session: Session, project: Project
) -> None:
    """A delta that drops a relationship re-checks the deletions at its endpoints."""

    with schema_owner(db_session):
        install_readiness_log_triggers(db_session)
    world = _World(db_session, project, random.Random(0))
    lonely = world._entity("lonely")
    other = world._entity("other")
    db_session.add(world._relationship(lonely.id, other.id, "near"))
    db_session.commit()
    relationship = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.from_entity_id == lonely.id)
    ).one()
    with selected_branch_scope(world.branch.id):
        record_branch_deletion(
            db_session, relationship, resource_kind="relationship", display_name="near"
        )
        record_branch_deletion(db_session, lonely, resource_kind="entity", display_name="lonely")
        db_session.flush()
    db_session.commit()
    _commit_all(world)
    world.compare()
    assert world.ready == 1
    with selected_branch_scope(world.branch.id):
        revert_committed_changes(
            db_session,
            branch=world.branch,
            actor_id=None,
            message="Keep the relationship",
            changes=db_session.exec(
                select(ProjectBranchChange).where(
                    ProjectBranchChange.branch_id == world.branch.id,
                    ProjectBranchChange.resource_kind == "relationship",
                )
            ).all(),
        )
    db_session.commit()
    world.compare()
    assert world.incremental == 1


def test_compaction_relabels_are_not_logged(db_session: Session, project: Project) -> None:
    """A relabel under Main compaction's marker changes no Main-visible state."""

    with schema_owner(db_session):
        install_readiness_log_triggers(db_session)
    world = _World(db_session, project, random.Random(0))
    row = world.main[0]

    def logged() -> int:
        return int(
            db_session.execute(
                text(
                    "SELECT count(*) FROM project_branch_readiness_log "
                    "WHERE project_id = :project AND :id = ANY(ids) AND table_name = 'entities'"
                ),
                {"project": project.id, "id": row.id},
            ).scalar_one()
        )

    before = logged()
    db_session.execute(text("SELECT set_config('lodge.main_compaction', 'on', true)"))
    db_session.execute(
        text("UPDATE entities SET project_branch_id = NULL WHERE id = :id"), {"id": row.id}
    )
    assert logged() == before
    db_session.execute(text("SELECT set_config('lodge.main_compaction', 'off', true)"))
    db_session.execute(
        text("UPDATE entities SET properties = '{\"tier\": 1}' WHERE id = :id"), {"id": row.id}
    )
    assert logged() == before + 1
