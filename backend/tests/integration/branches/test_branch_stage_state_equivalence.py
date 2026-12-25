"""O(1) stage all reads exactly like the per-row staging it replaced.

Random sequences of writes (ledger upserts and write-guard flushes), stage all,
unstage all, selective stage and unstage, commits and reverts run against the
real branch and against a model of the old per-row semantics, where stage all
flipped ``staged`` on every change with an uncommitted current version and
every write unstaged its change. After every step each reader agrees with the
model: the Python helper, the SQL predicate, the listing filters, the state
summary, and what a commit records.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope, selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_change_queries import (
    count_branch_changes,
    list_branch_changes,
    set_change_staged,
    stage_changes,
    stage_selection,
    summarize_branch_changes,
)
from backend.modules.project_branches.branch_commit_bulk import commit_staged_changes
from backend.modules.project_branches.branch_revert_inline import revert_committed_changes
from backend.modules.project_branches.branches import record_branch_change
from backend.modules.project_branches.stage_state import (
    change_state,
    load_stage_state,
    stage_all,
    staged_fingerprint,
    staged_sql,
    unstage_all,
)

pytestmark = pytest.mark.integration


@dataclass
class _Row:
    """The old model: every staging operation wrote these on the row itself."""

    after: str | None
    committed: str | None = None
    staged: bool = False
    staged_fp: str | None = None
    change_type: str = "created"


class _World:
    def __init__(self, session: Session, project: Project, rng: random.Random) -> None:
        self.session, self.project, self.rng = session, project, rng
        self.branch = ProjectBranch(
            tenant_id=project.tenant_id, project_id=project.id, name=f"s-{uuid.uuid4().hex[:8]}"
        )
        session.add(self.branch)
        session.commit()
        self.model: dict[uuid.UUID, _Row] = {}
        self.documents = [uuid.uuid4() for _ in range(6)]
        self.entities: list[uuid.UUID] = []

    # ------------------------------------------------------------ operations

    def _rows(self) -> dict[uuid.UUID, ProjectBranchChange]:
        self.session.expire_all()
        rows = self.session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == self.branch.id)
        ).all()
        return {row.id: row for row in rows}

    def _sync_writes(self) -> None:
        """A write resets the old row: unstaged, with the version it wrote."""

        for row_id, row in self._rows().items():
            known = self.model.get(row_id)
            if known is None:
                self.model[row_id] = _Row(after=row.after_fingerprint, change_type=row.change_type)
            elif self._written(row_id):
                known.after, known.staged, known.staged_fp = row.after_fingerprint, False, None
                known.change_type = row.change_type

    def _written(self, row_id: uuid.UUID) -> bool:
        return row_id in self.written

    def write_ledger(self) -> None:
        resource = self.rng.choice(self.documents)
        value = self.rng.choice([0, 1, 2])  # repeats: an unchanged write still unstages
        with project_branch_scope(self.branch.id):
            change = record_branch_change(
                self.session,
                project_id=self.project.id,
                tenant_id=self.project.tenant_id,
                resource_kind="document",
                resource_id=resource,
                display_name=f"doc {resource.hex[:4]}",
                change_type=self.rng.choice(["created", "updated"]),
                details={"value": value},
            )
        assert change is not None
        self.written = {change.id}

    def write_guarded(self) -> None:
        with selected_branch_scope(self.branch.id):
            if self.entities and self.rng.random() < 0.7:
                row = self.session.get(Entity, self.rng.choice(self.entities))
                assert row is not None
                row.properties = {"v": self.rng.randint(0, 2)}
                self.session.add(row)
            else:
                row = Entity(
                    tenant_id=self.project.tenant_id,
                    project_id=self.project.id,
                    entity_type="player",
                    canonical_name=f"e{len(self.entities)}",
                    aliases=[],
                    properties={},
                    source_locator={"url": "https://example.test"},
                    project_branch_id=self.branch.id,
                )
                self.session.add(row)
                self.entities.append(row.id)
            self.session.flush()
            row_id = row.id
        self.written = {
            change.id
            for change in self._rows().values()
            if change.resource_id == row_id and change.resource_kind == "entity"
        }

    def stage_all(self) -> None:
        stage_all(self.session, self.branch)
        for row in self.model.values():
            if not row.staged and row.after is not None and row.after != row.committed:
                row.staged, row.staged_fp = True, row.after

    def unstage_all(self) -> None:
        unstage_all(self.session, self.branch)
        for row in self.model.values():
            row.staged, row.staged_fp = False, None

    def selective(self, staged: bool) -> None:
        rows = self._rows()
        picked = self.rng.sample(sorted(rows), k=min(len(rows), self.rng.randint(1, 3)))
        arm = self.rng.random()
        if arm < 0.3:
            # The set-based bulk path the public stage endpoint uses.
            stage_selection(
                self.session,
                branch=self.branch,
                changes=[rows[row_id] for row_id in picked],
                filters={},
                staged=staged,
                actor_id=None,
            )
        elif arm < 0.6:
            stage_changes(
                self.session,
                branch=self.branch,
                changes=[rows[row_id] for row_id in picked],
                staged=staged,
                actor_id=None,
            )
        else:
            for row_id in picked:
                if rows[row_id].after_fingerprint is not None:
                    set_change_staged(
                        self.session,
                        branch=self.branch,
                        change_id=row_id,
                        staged=staged,
                        actor_id=None,
                    )
        for row_id in picked:
            row = self.model[row_id]
            if row.after is None:
                continue
            row.staged, row.staged_fp = staged, (row.after if staged else None)

    def selective_matching(self, staged: bool) -> None:
        """The endpoint's filtered, limited selection: the first flips in review order."""

        kind = self.rng.choice(["document", "entity"])
        limit = self.rng.randint(1, 4)
        stage_selection(
            self.session,
            branch=self.branch,
            changes=None,
            filters={"kinds": [kind]},
            staged=staged,
            actor_id=None,
            limit=limit,
        )
        flips = sorted(
            (
                change
                for row_id, change in self._rows().items()
                if change.resource_kind == kind
                and self.model[row_id].after is not None
                and self.model[row_id].staged != staged
                and (not staged or self.model[row_id].after != self.model[row_id].committed)
            ),
            key=lambda change: (change.display_name, str(change.id)),
        )
        for change in flips[:limit]:
            row = self.model[change.id]
            row.staged, row.staged_fp = staged, (row.after if staged else None)

    def commit(self) -> None:
        if not any(row.staged for row in self.model.values()):
            with pytest.raises(ValueError, match="stage at least one change"):
                commit_staged_changes(
                    self.session, branch=self.branch, actor_id=None, message="Nothing"
                )
            return
        commit_staged_changes(self.session, branch=self.branch, actor_id=None, message="Work")
        for row in self.model.values():
            if row.staged:
                row.committed, row.staged, row.staged_fp = row.staged_fp, False, None

    def revert(self) -> None:
        rows = self._rows()
        committed = [row_id for row_id, row in self.model.items() if row.committed is not None]
        if not committed:
            return
        picked = self.rng.sample(committed, k=min(len(committed), 2))
        revert_committed_changes(
            self.session,
            branch=self.branch,
            actor_id=None,
            message="Undo",
            changes=[rows[row_id] for row_id in picked],
        )
        for row_id in picked:
            row = self.model[row_id]
            row.committed, row.staged, row.staged_fp = None, False, None

    def step(self) -> str:
        self.written: set[uuid.UUID] = set()
        op = self.rng.choice(
            [
                "write_ledger",
                "write_ledger",
                "write_guarded",
                "write_guarded",
                "stage_all",
                "stage_all",
                "unstage_all",
                "stage",
                "stage",
                "unstage",
                "unstage",
                "stage_matching",
                "unstage_matching",
                "commit",
                "commit",
                "revert",
            ]
        )
        if op in {"stage", "unstage"}:
            if self.model:
                self.selective(op == "stage")
        elif op in {"stage_matching", "unstage_matching"}:
            self.selective_matching(op == "stage_matching")
        else:
            getattr(self, op)()
        self._sync_writes()
        self.session.commit()
        return op

    # ---------------------------------------------------------------- checks

    def compare(self) -> None:
        rows = self._rows()
        stage = load_stage_state(self.session, self.branch.id)
        expected_staged = {row_id for row_id, row in self.model.items() if row.staged}
        assert set(rows) == set(self.model)
        for row_id, change in rows.items():
            row = self.model[row_id]
            assert change.after_fingerprint == row.after
            assert change.committed_fingerprint == row.committed, change.display_name
            assert staged_fingerprint(change, stage) == row.staged_fp, change.display_name
        listed = list_branch_changes(self.session, self.branch, staged=True)
        assert {change.id for change in listed} == expected_staged
        assert count_branch_changes(self.session, self.branch, staged=True) == len(expected_staged)
        assert count_branch_changes(self.session, self.branch, states=["staged"]) == len(
            expected_staged
        )
        states: dict[str, int] = {}
        for row_id, change in rows.items():
            state = change_state(change, row_id in expected_staged)
            states[state] = states.get(state, 0) + 1
        assert summarize_branch_changes(self.session, self.branch)["by_state"] == states
        raw = self.session.execute(
            text(
                "SELECT change.id FROM project_branch_changes AS change "
                f"WHERE change.branch_id = :branch AND {staged_sql('change', stage)}"
            ),
            {"branch": self.branch.id},
        ).scalars()
        assert set(raw) == expected_staged


@pytest.mark.parametrize("seed", range(12))
def test_stage_all_reads_like_per_row_staging(
    db_session: Session, project: Project, seed: int
) -> None:
    world = _World(db_session, project, random.Random(seed))
    ops: list[str] = []
    for _ in range(70):
        ops.append(world.step())
        try:
            world.compare()
        except AssertionError as error:
            raise AssertionError(f"seed {seed} after {ops}") from error
    assert {"stage_all", "commit"} <= set(ops)
