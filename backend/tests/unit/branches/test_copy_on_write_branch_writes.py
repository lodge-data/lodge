"""Branch-capable resources fork on write instead of refusing it.

Branch isolation shipped as a write guard with copy-on-write as the escape,
but the escape was opt-in and most mutation paths never took it. Every test
here drives a real service entry point from inside a checked-out branch, so it
fails with ``BranchScopeViolation`` (or silently reads Main's row back) without
the fix, and proves the three properties that make the fork correct: the branch
gets its own copy, Main is untouched, and a second call reuses the same copy
rather than forking again or claiming the resource vanished.

Every read here happens inside ``selected_branch_scope``. Reading from Main
after a branch write would report success on work that never happened.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.documents.reports import Report, ReportCreate, ReportUpdate
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.glossary.service import (
    GLOSSARY_TERM_RESOURCE_KIND,
    create_term,
    delete_term,
    get_term,
    list_terms,
    update_term,
)
from backend.modules.ontology.identity_resolution.contract_admin import (
    disable_active_contracts,
)
from backend.modules.reports.service import (
    REPORT_RESOURCE_KIND,
    ReportNotFoundError,
    create_report,
    delete_report,
    get_report,
    list_reports,
    update_report,
)
from backend.modules.versions import restore_document_metadata, snapshot_document

pytestmark = pytest.mark.unit


def _branch(db_session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def _changes(
    db_session: Session,
    branch: ProjectBranch,
    resource_kind: str,
) -> list[ProjectBranchChange]:
    return list(
        db_session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_kind == resource_kind)
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _row_on_main(db_session: Session, model: type, row_id: uuid.UUID):
    return db_session.exec(
        select(model)
        .where(col(model.id) == row_id)
        .where(col(model.project_branch_id).is_(None))
        .execution_options(include_all_project_branches=True)
    ).first()


class TestReportBranchWrites:
    """PUT /projects/{id}/reports/{id} from inside a checked-out branch."""

    def test_update_forks_instead_of_mutating_main(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        report = create_report(
            db_session,
            project.id,
            ReportCreate(title="Season review", body_markdown="draft", asset_refs=[]),
            actor_id=admin_user.id,
        )
        db_session.commit()
        main_id = report.id
        branch = _branch(db_session, project, "report-edit")

        with selected_branch_scope(branch.id):
            updated = update_report(
                db_session,
                project.id,
                main_id,
                ReportUpdate(body_markdown="branch draft"),
                actor_id=admin_user.id,
            )
            db_session.commit()
            assert updated.id != main_id
            assert updated.project_branch_id == branch.id
            assert updated.body_markdown == "branch draft"

            # The operator still holds the Main id; it must resolve to the copy.
            assert get_report(db_session, project.id, main_id).id == updated.id
            # And the branch sees exactly one report, not Main's beside the copy.
            visible = list_reports(db_session, project.id)
            assert [row.id for row in visible] == [updated.id]

        main_row = _row_on_main(db_session, Report, main_id)
        assert main_row is not None
        assert main_row.body_markdown == "draft"

    def test_second_update_reuses_the_same_working_copy(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        report = create_report(
            db_session,
            project.id,
            ReportCreate(title="Season review", body_markdown="draft", asset_refs=[]),
            actor_id=admin_user.id,
        )
        db_session.commit()
        main_id = report.id
        branch = _branch(db_session, project, "report-edit-twice")

        with selected_branch_scope(branch.id):
            first = update_report(
                db_session,
                project.id,
                main_id,
                ReportUpdate(body_markdown="one"),
                actor_id=admin_user.id,
            )
            db_session.commit()
            first_id = first.id
            second = update_report(
                db_session,
                project.id,
                main_id,
                ReportUpdate(body_markdown="two"),
                actor_id=admin_user.id,
            )
            db_session.commit()
            assert second.id == first_id
            assert second.body_markdown == "two"
            assert len(_changes(db_session, branch, REPORT_RESOURCE_KIND)) == 1

    def test_delete_tombstones_the_branch_and_leaves_main_standing(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        report = create_report(
            db_session,
            project.id,
            ReportCreate(title="Season review", body_markdown="draft", asset_refs=[]),
            actor_id=admin_user.id,
        )
        db_session.commit()
        main_id = report.id
        branch = _branch(db_session, project, "report-delete")

        with selected_branch_scope(branch.id):
            delete_report(db_session, project.id, main_id)
            db_session.commit()
            assert list_reports(db_session, project.id) == []
            with pytest.raises(ReportNotFoundError):
                get_report(db_session, project.id, main_id)

        assert _row_on_main(db_session, Report, main_id) is not None
        changes = _changes(db_session, branch, REPORT_RESOURCE_KIND)
        assert [change.change_type for change in changes] == ["deleted"]
        assert changes[0].logical_resource_id == main_id

    def test_main_behaviour_is_unchanged(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        report = create_report(
            db_session,
            project.id,
            ReportCreate(title="Season review", body_markdown="draft", asset_refs=[]),
            actor_id=admin_user.id,
        )
        db_session.commit()

        updated = update_report(
            db_session,
            project.id,
            report.id,
            ReportUpdate(body_markdown="edited on main"),
            actor_id=admin_user.id,
        )
        db_session.commit()
        assert updated.id == report.id
        assert updated.project_branch_id is None

        delete_report(db_session, project.id, report.id)
        db_session.commit()
        assert _row_on_main(db_session, Report, report.id) is None


class TestGlossaryBranchWrites:
    def test_project_term_forks_and_main_keeps_its_definition(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        term = create_term(
            db_session,
            term="Recruit",
            definition="a prospective athlete",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        main_id = term.id
        branch = _branch(db_session, project, "glossary-edit")

        with selected_branch_scope(branch.id):
            updated = update_term(
                db_session,
                main_id,
                definition="an athlete under evaluation",
                tenant_id=project.tenant_id,
            )
            db_session.commit()
            assert updated is not None
            assert updated.id != main_id
            assert updated.project_branch_id == branch.id

            again = update_term(
                db_session,
                main_id,
                status="proposed",
                tenant_id=project.tenant_id,
            )
            db_session.commit()
            assert again is not None
            assert again.id == updated.id
            assert len(_changes(db_session, branch, GLOSSARY_TERM_RESOURCE_KIND)) == 1

            visible = list_terms(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
            )
            assert [row.id for row in visible] == [updated.id]

        main_row = _row_on_main(db_session, GlossaryTerm, main_id)
        assert main_row is not None
        assert main_row.definition == "a prospective athlete"
        assert main_row.status == "approved"

    def test_project_term_delete_leaves_main_standing(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        term = create_term(
            db_session,
            term="Redshirt",
            definition="a deferred season",
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        main_id = term.id
        branch = _branch(db_session, project, "glossary-delete")

        with selected_branch_scope(branch.id):
            assert delete_term(db_session, main_id, tenant_id=project.tenant_id) is True
            db_session.commit()
            assert get_term(db_session, main_id, tenant_id=project.tenant_id) is None

        assert _row_on_main(db_session, GlossaryTerm, main_id) is not None

    def test_tenant_wide_term_refuses_the_branch_write_and_says_why(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A tenant term belongs to no project, so it belongs to no branch.

        Forking it is impossible (branch changes are project-keyed) and writing
        it through would change every other project's glossary with nothing to
        review at merge, so the refusal is deliberate and has to name the
        remedy.
        """

        term = create_term(db_session, term="Tenant term", definition="shared")
        db_session.commit()
        branch = _branch(db_session, project, "glossary-tenant")

        with selected_branch_scope(branch.id):
            with pytest.raises(BranchScopeViolation) as excinfo:
                update_term(db_session, term.id, definition="changed")
            assert "switch to Main" in str(excinfo.value)
        db_session.rollback()

        assert _row_on_main(db_session, GlossaryTerm, term.id).definition == "shared"


class TestDocumentVersionRestoreInBranch:
    def test_restore_forks_the_document_and_leaves_main_alone(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        doc = Document(
            id=uuid.uuid4(),
            title="Original title",
            source_path="/tmp/orig.pdf",
            mime_type="application/pdf",
            project_id=project.id,
            tenant_id=project.tenant_id,
            content_hash="h1",
            chunk_count=0,
            processing_status="complete",
            kind="text",
        )
        db_session.add(doc)
        db_session.commit()
        version = snapshot_document(db_session, doc.id)
        db_session.commit()

        doc.title = "Renamed on main"
        db_session.add(doc)
        db_session.commit()
        main_id = doc.id
        branch = _branch(db_session, project, "restore-doc")

        with selected_branch_scope(branch.id):
            restored = restore_document_metadata(
                db_session,
                version.id,
                actor_id=admin_user.id,
            )
            db_session.commit()
            assert restored.id != main_id
            assert restored.project_branch_id == branch.id
            assert restored.title == "Original title"

            # Restoring again finds the copy through the change link rather
            # than forking a second one or reporting the document missing.
            second = restore_document_metadata(
                db_session,
                version.id,
                actor_id=admin_user.id,
            )
            db_session.commit()
            assert second.id == restored.id
            assert len(_changes(db_session, branch, "document")) == 1

        main_row = _row_on_main(db_session, Document, main_id)
        assert main_row is not None
        assert main_row.title == "Renamed on main"


class TestResolutionContractLineage:
    def test_branch_supersedes_its_own_lineage_only(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        """Authoring a contract in a branch must not disable Main's.

        The supersede sweep ran unscoped, so a branch resolution run picked up
        Main's active contract and tried to flip ``enabled`` on it -- rejected
        at flush after the run had already classified every pair.
        """

        main_contract = EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            version=1,
            enabled=True,
        )
        db_session.add(main_contract)
        db_session.commit()
        main_contract_id = main_contract.id
        branch = _branch(db_session, project, "contract-lineage")

        with selected_branch_scope(branch.id):
            branch_contract = EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="person",
                version=2,
                enabled=True,
            )
            db_session.add(branch_contract)
            db_session.commit()
            assert branch_contract.project_branch_id == branch.id

            disable_active_contracts(
                db_session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="person",
            )
            db_session.commit()
            assert branch_contract.enabled is False

        main_row = _row_on_main(db_session, EntityResolutionContract, main_contract_id)
        assert main_row is not None
        assert main_row.enabled is True
