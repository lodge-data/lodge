"""Tests for term-to-asset assignment helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.documents.documents import Document
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.glossary import (
    assets_for_term,
    attach_term,
    create_term,
    delete_term,
    detach_term,
    terms_for_asset,
)
from backend.modules.glossary.assignments import GlossaryAssetNotFoundError

pytestmark = pytest.mark.unit


def _asset(db_session: Session, project: Project, kind: AssetKind) -> uuid.UUID:
    if kind == AssetKind.DOCUMENT:
        row = Document(
            project_id=project.id,
            tenant_id=project.tenant_id,
            title="Glossary source",
            source_path=f"/seed/{uuid.uuid4().hex}",
        )
    else:
        row = DataTable(
            project_id=project.id,
            tenant_id=project.tenant_id,
            display_name="Glossary table",
            pg_table_name=f"glossary_{uuid.uuid4().hex}",
        )
    db_session.add(row)
    db_session.flush()
    return row.id


class TestAttachTerm:
    def test_attach_creates_link(self, db_session: Session, project: Project) -> None:
        t = create_term(db_session, term="Revenue", tenant_id=project.tenant_id)
        db_session.commit()
        asset_id = _asset(db_session, project, AssetKind.DATATABLE)
        link = attach_term(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            term_id=t.id,
        )
        db_session.commit()
        assert link.term_id == t.id

    def test_attach_is_idempotent(self, db_session: Session, project: Project) -> None:
        t = create_term(db_session, term="Idem", tenant_id=project.tenant_id)
        db_session.commit()
        asset_id = _asset(db_session, project, AssetKind.DATATABLE)
        for _ in range(3):
            attach_term(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=asset_id,
                term_id=t.id,
            )
        db_session.commit()
        rows = terms_for_asset(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
        )
        assert len(rows) == 1


class TestDetachTerm:
    def test_detach_removes_link(self, db_session: Session, project: Project) -> None:
        t = create_term(db_session, term="Detach", tenant_id=project.tenant_id)
        asset_id = _asset(db_session, project, AssetKind.DOCUMENT)
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            term_id=t.id,
        )
        db_session.commit()
        removed = detach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            term_id=t.id,
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        assert removed is True
        assert (
            terms_for_asset(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=asset_id,
                tenant_id=project.tenant_id,
            )
            == []
        )

    def test_detach_missing_returns_false(self, db_session: Session) -> None:
        assert (
            detach_term(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=uuid.uuid4(),
                term_id=uuid.uuid4(),
            )
            is False
        )


class TestTermsForAsset:
    def test_alphabetical_order(self, db_session: Session, project: Project) -> None:
        asset_id = _asset(db_session, project, AssetKind.DATATABLE)
        tc = create_term(db_session, term="Charlie", tenant_id=project.tenant_id)
        ta = create_term(db_session, term="Alpha", tenant_id=project.tenant_id)
        tb = create_term(db_session, term="Bravo", tenant_id=project.tenant_id)
        db_session.commit()
        for term in (tc, ta, tb):
            attach_term(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=asset_id,
                term_id=term.id,
            )
        db_session.commit()
        names = [
            r.term
            for r in terms_for_asset(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=asset_id,
                tenant_id=project.tenant_id,
            )
        ]
        assert names == ["Alpha", "Bravo", "Charlie"]


class TestAssetsForTerm:
    def test_returns_every_asset_carrying_the_term(
        self, db_session: Session, project: Project
    ) -> None:
        t = create_term(db_session, term="Shared", tenant_id=project.tenant_id)
        db_session.commit()
        a = _asset(db_session, project, AssetKind.DOCUMENT)
        b = _asset(db_session, project, AssetKind.DATATABLE)
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=a,
            term_id=t.id,
        )
        attach_term(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=b,
            term_id=t.id,
        )
        db_session.commit()
        rows = assets_for_term(db_session, t.id, tenant_id=project.tenant_id)
        assets = {(r.asset_kind, r.asset_id) for r in rows}
        assert assets == {("document", a), ("datatable", b)}


class TestCascade:
    def test_term_deletion_cascades_to_assignments(
        self, db_session: Session, project: Project
    ) -> None:
        """ON DELETE CASCADE on term_id — dropping a term wipes the
        assignments so the per-asset view never sees dangling IDs."""
        t = create_term(db_session, term="Doomed", tenant_id=project.tenant_id)
        asset_id = _asset(db_session, project, AssetKind.DOCUMENT)
        attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            term_id=t.id,
        )
        db_session.commit()
        delete_term(db_session, t.id, tenant_id=project.tenant_id)
        db_session.commit()
        rows = assets_for_term(db_session, t.id, tenant_id=project.tenant_id)
        assert rows == []


class TestTenantIsolation:
    def test_attach_respects_tenant(self, db_session: Session, project: Project) -> None:
        t_a = project.tenant_id
        term = create_term(db_session, term="Tenant", tenant_id=t_a)
        db_session.commit()
        asset_id = _asset(db_session, project, AssetKind.DATATABLE)
        attach_term(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            term_id=term.id,
            tenant_id=t_a,
        )
        db_session.commit()
        # Pre-tenant-scoping caller can't see tenant-A's assignments.
        assert (
            terms_for_asset(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=asset_id,
                tenant_id=None,
            )
            == []
        )
        tenant_view = terms_for_asset(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            tenant_id=t_a,
        )
        assert len(tenant_view) == 1


def test_branch_assignment_is_not_visible_to_main_or_sibling(
    db_session: Session, project: Project
) -> None:
    term = create_term(db_session, term="Branch term", tenant_id=project.tenant_id)
    document_id = _asset(db_session, project, AssetKind.DOCUMENT)
    first = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="First glossary branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    second = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Second glossary branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add_all([first, second])
    db_session.commit()

    with selected_branch_scope(first.id):
        assignment = attach_term(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=document_id,
            term_id=term.id,
            tenant_id=project.tenant_id,
        )
        assert assignment.project_branch_id == first.id
        assert [
            row.id
            for row in terms_for_asset(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=document_id,
                tenant_id=project.tenant_id,
            )
        ] == [term.id]
        branch_document = Document(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=first.id,
            title="Branch document",
            source_path=f"/seed/{uuid.uuid4().hex}",
        )
        db_session.add(branch_document)
        db_session.flush()
    for branch_id in (None, second.id):
        with selected_branch_scope(branch_id):
            assert (
                terms_for_asset(
                    db_session,
                    asset_kind=AssetKind.DOCUMENT,
                    asset_id=document_id,
                    tenant_id=project.tenant_id,
                )
                == []
            )
            assert (
                assets_for_term(
                    db_session,
                    term.id,
                    tenant_id=project.tenant_id,
                )
                == []
            )
    with selected_branch_scope(second.id):
        with pytest.raises(GlossaryAssetNotFoundError, match="Asset not found"):
            attach_term(
                db_session,
                asset_kind=AssetKind.DOCUMENT,
                asset_id=branch_document.id,
                term_id=term.id,
                tenant_id=project.tenant_id,
            )
