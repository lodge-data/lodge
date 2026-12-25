"""Agent control tools edit branch copies instead of refusing the write.

Branch isolation shipped as a write guard: mutating a Main-owned row from
inside a branch raises at flush. Copy-on-write is the escape, but the agent's
control surface never took it, so the operator was blocked from ordinary work
and the tool reported a missing capability. These cover the three paths the
operator hit hardest: retiring a tabular mapping, renaming a workspace whose
id is the Main id, and merging a pair of inherited duplicate relationships.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.ontology_relationship_merge import merge_duplicate_relationship
from backend.core.agent.ontology_workspace.control_workspace_actions import (
    OntologyWorkspaceActionsMixin,
)
from backend.core.agent.ontology_workspace.shared import _resolve_workspace
from backend.core.agent.ontology_workspace.tabular_controls import retire_table_mapping
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import project_branch_scope, selected_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.workspaces.ontology import OntologyWorkspace

pytestmark = pytest.mark.integration


def _branch(session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=utcnow(),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _reload(session: Session, model, row_id: uuid.UUID):
    """Read one row by primary key regardless of the ambient branch scope."""
    session.expire_all()
    return session.exec(
        select(model)
        .where(col(model.id) == row_id)
        .execution_options(include_all_project_branches=True)
    ).first()


def _changes(session: Session, branch: ProjectBranch, kind: str) -> list[ProjectBranchChange]:
    return list(
        session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_kind == kind)
            .execution_options(include_all_project_branches=True)
        ).all()
    )


class TestRetireTabularMapping:
    """The exact operator-reported failure: retiring a Main-owned mapping."""

    def _mapping(self, session: Session, project: Project) -> TabularOntologyMapping:
        table = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Rosters",
            pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
            columns=[{"name": "player", "type": "TEXT"}],
            row_count=3,
            source_filename="rosters.csv",
        )
        session.add(table)
        session.commit()
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            name="Rosters to Player",
            schema_fingerprint="fingerprint",
            mapping_config={"entity_mappings": []},
        )
        session.add(mapping)
        session.commit()
        session.refresh(mapping)
        return mapping

    def test_retiring_inside_a_branch_forks_and_leaves_main_active(
        self, db_session: Session, project: Project
    ) -> None:
        mapping = self._mapping(db_session, project)
        branch = _branch(db_session, project, "Retire branch")

        with project_branch_scope(branch.id):
            result = retire_table_mapping(
                db_session,
                project=project,
                actor_id=None,
                tool_input={
                    "mapping_id": str(mapping.id),
                    "confirm_retire": [mapping.name],
                },
            )
            db_session.commit()

        assert result["status"] == "retired"
        working_id = uuid.UUID(result["mapping_id"])
        assert working_id != mapping.id

        working = _reload(db_session, TabularOntologyMapping, working_id)
        assert working is not None
        assert working.project_branch_id == branch.id
        assert working.status == "retired"

        main = _reload(db_session, TabularOntologyMapping, mapping.id)
        assert main is not None
        assert main.project_branch_id is None
        assert main.status == "active"

    def test_retiring_twice_reuses_the_same_working_copy(
        self, db_session: Session, project: Project
    ) -> None:
        mapping = self._mapping(db_session, project)
        branch = _branch(db_session, project, "Retire twice branch")
        tool_input = {"mapping_id": str(mapping.id), "confirm_retire": [mapping.name]}

        with project_branch_scope(branch.id):
            first = retire_table_mapping(
                db_session, project=project, actor_id=None, tool_input=tool_input
            )
            db_session.commit()
            # The operator still holds the Main id, so the second call passes it
            # again; it has to resolve to the copy the first call made.
            second = retire_table_mapping(
                db_session, project=project, actor_id=None, tool_input=tool_input
            )
            db_session.commit()

        assert first["mapping_id"] == second["mapping_id"]
        assert len(_changes(db_session, branch, "tabular_ontology_mapping")) == 1

    def test_retiring_on_main_still_edits_the_main_row(
        self, db_session: Session, project: Project
    ) -> None:
        mapping = self._mapping(db_session, project)

        result = retire_table_mapping(
            db_session,
            project=project,
            actor_id=None,
            tool_input={"mapping_id": str(mapping.id), "confirm_retire": [mapping.name]},
        )
        db_session.commit()

        assert result["mapping_id"] == str(mapping.id)
        main = _reload(db_session, TabularOntologyMapping, mapping.id)
        assert main is not None
        assert main.status == "retired"
        assert main.project_branch_id is None


class _RenameController(OntologyWorkspaceActionsMixin):
    """Minimal stand-in for the Ontology Studio control tool.

    Only the collaborators the rename action reaches are supplied; access
    checks and provenance emission are exercised by their own tests and are
    not what this file is about.
    """

    def __init__(
        self, session: Session, project: Project, workspace_id: uuid.UUID, admin_user: User
    ) -> None:
        self._session = session
        self._project_id = project.id
        self._user_id = None
        self._invocation_context = None
        self._target_workspace_id = workspace_id
        self._auth_user = AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        )

    @contextmanager
    def _session_factory(self):
        yield self._session

    def _require_write_access(self, session, *, required_role: str) -> None:
        return None

    def _require_admin_write(self, session) -> None:
        return None

    def _record_workspace_action(self, session, row, **kwargs) -> int:
        return 0

    def _workspace_id(self, tool_input) -> uuid.UUID:
        return self._target_workspace_id

    def _anchor_workspace(self, session, tool_input):
        return _resolve_workspace(
            session, self._project_id, self._workspace_id(tool_input), self._auth_user
        )


class TestRenameOntologyWorkspace:
    """The Data Map belongs to the project, so no checkout can rename it."""

    def _workspace(self, session: Session, project: Project) -> OntologyWorkspace:
        workspace = OntologyWorkspace(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Claims ops",
            description="Main copy",
        )
        session.add(workspace)
        session.commit()
        session.refresh(workspace)
        return workspace

    @pytest.mark.parametrize("inside_a_branch", [True, False])
    def test_a_rename_is_refused_and_changes_nothing(
        self, db_session: Session, project: Project, admin_user: User, inside_a_branch: bool
    ) -> None:
        workspace = self._workspace(db_session, project)
        branch = _branch(db_session, project, "Rename branch")
        controller = _RenameController(db_session, project, workspace.id, admin_user)

        with selected_branch_scope(branch.id if inside_a_branch else None):
            with pytest.raises(ValueError, match="cannot be renamed"):
                controller._rename_workspace({"name": "Claims ops (renamed)"})
            db_session.commit()

        assert _changes(db_session, branch, "ontology_workspace") == []
        main = _reload(db_session, OntologyWorkspace, workspace.id)
        assert main is not None
        assert main.project_branch_id is None
        assert main.name == "Claims ops"


class TestMergeDuplicateRelationship:
    """A branch merging two inherited duplicates must not delete Main's edge."""

    def _entity(self, session: Session, project: Project, name: str) -> Entity:
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            canonical_name=name,
            entity_type="person",
        )
        session.add(entity)
        session.commit()
        session.refresh(entity)
        return entity

    def _pair(
        self, session: Session, project: Project
    ) -> tuple[EntityRelationship, EntityRelationship]:
        left = self._entity(session, project, "Ada Lovelace")
        right = self._entity(session, project, "Analytical Engine")
        rows = []
        for properties in ({"role": "designer"}, {"note": "second source"}):
            relationship = EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=left.id,
                to_entity_id=right.id,
                relationship_type="worked_on",
                properties=properties,
            )
            session.add(relationship)
            rows.append(relationship)
        session.commit()
        for relationship in rows:
            session.refresh(relationship)
        return rows[0], rows[1]

    def test_merging_inside_a_branch_forks_the_keeper_and_spares_main(
        self, db_session: Session, project: Project
    ) -> None:
        keeper, victim = self._pair(db_session, project)
        branch = _branch(db_session, project, "Merge branch")

        with project_branch_scope(branch.id):
            result = merge_duplicate_relationship(
                db_session,
                keeper=keeper,
                victim=victim,
                evidence="same source row delivered twice",
            )
            db_session.commit()

        working_id = uuid.UUID(result["keeper_relationship_id"])
        assert working_id != keeper.id

        working = _reload(db_session, EntityRelationship, working_id)
        assert working is not None
        assert working.project_branch_id == branch.id
        assert working.properties["note"] == "second source"

        main_keeper = _reload(db_session, EntityRelationship, keeper.id)
        assert main_keeper is not None
        assert "note" not in (main_keeper.properties or {})
        # The victim is Main-owned; the branch tombstones it rather than
        # destroying an edge Main and every other branch still reads.
        main_victim = _reload(db_session, EntityRelationship, victim.id)
        assert main_victim is not None
        assert main_victim.project_branch_id is None

        deletions = [
            change
            for change in _changes(db_session, branch, "relationship")
            if change.change_type == "deleted"
        ]
        assert [change.resource_id for change in deletions] == [victim.id]

    def test_merging_on_main_deletes_the_victim_outright(
        self, db_session: Session, project: Project
    ) -> None:
        keeper, victim = self._pair(db_session, project)

        result = merge_duplicate_relationship(
            db_session,
            keeper=keeper,
            victim=victim,
            evidence="same source row delivered twice",
        )
        db_session.commit()

        assert result["keeper_relationship_id"] == str(keeper.id)
        assert _reload(db_session, EntityRelationship, victim.id) is None
        main_keeper = _reload(db_session, EntityRelationship, keeper.id)
        assert main_keeper is not None
        assert main_keeper.properties["note"] == "second source"
