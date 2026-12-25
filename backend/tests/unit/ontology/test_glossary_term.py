"""Tests for the glossary_terms model + CRUD/tree helpers."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.glossary import (
    create_term,
    delete_term,
    get_term,
    list_terms,
    term_tree,
    update_term,
)
from backend.modules.glossary.service import UnknownTermStatusError

pytestmark = pytest.mark.unit


class TestCreateTerm:
    def test_tenant_wide_default(self, db_session: Session) -> None:
        t = create_term(db_session, term="Revenue", definition="gross sales")
        db_session.commit()
        assert t.project_id is None
        assert t.status == "approved"

    def test_project_scoped(self, db_session: Session, project: Project) -> None:
        t = create_term(db_session, term="Region", project_id=project.id)
        db_session.commit()
        assert t.project_id == project.id

    def test_hierarchy(self, db_session: Session) -> None:
        root = create_term(db_session, term="Customer")
        db_session.commit()
        leaf = create_term(db_session, term="Active", parent_id=root.id)
        db_session.commit()
        assert leaf.parent_id == root.id

    def test_unknown_status_raises(self, db_session: Session) -> None:
        with pytest.raises(UnknownTermStatusError):
            create_term(db_session, term="Bad", status="unknown_state")

    def test_duplicate_within_scope_fails(self, db_session: Session) -> None:
        create_term(db_session, term="Dup")
        db_session.commit()
        with pytest.raises(IntegrityError):
            create_term(db_session, term="Dup")
            db_session.commit()
        db_session.rollback()

    def test_same_term_different_parents_ok(self, db_session: Session) -> None:
        customer = create_term(db_session, term="Customer")
        product = create_term(db_session, term="Product")
        db_session.commit()
        create_term(db_session, term="ID", parent_id=customer.id)
        create_term(db_session, term="ID", parent_id=product.id)
        db_session.commit()
        # Both ID rows coexist under different parents.


class TestUpdateTerm:
    def test_patch_fields(self, db_session: Session) -> None:
        t = create_term(db_session, term="Foo", definition="old")
        db_session.commit()
        updated = update_term(db_session, t.id, definition="new", status="deprecated")
        assert updated is not None
        assert updated.definition == "new"
        assert updated.status == "deprecated"

    def test_unset_parent(self, db_session: Session) -> None:
        root = create_term(db_session, term="Root")
        child = create_term(db_session, term="Child", parent_id=root.id)
        db_session.commit()
        promoted = update_term(db_session, child.id, unset_parent=True)
        assert promoted is not None
        assert promoted.parent_id is None

    def test_missing_id_returns_none(self, db_session: Session) -> None:
        assert update_term(db_session, uuid.uuid4(), term="x") is None


class TestDeleteTerm:
    def test_removes_row(self, db_session: Session) -> None:
        t = create_term(db_session, term="Soon")
        db_session.commit()
        assert delete_term(db_session, t.id) is True
        db_session.commit()
        assert get_term(db_session, t.id) is None

    def test_children_reparent_to_null(self, db_session: Session) -> None:
        """ON DELETE SET NULL on the self-FK preserves leaves so a
        category drop doesn't nuke its terms."""
        root = create_term(db_session, term="Category")
        child = create_term(db_session, term="Item", parent_id=root.id)
        db_session.commit()
        delete_term(db_session, root.id)
        db_session.commit()
        db_session.refresh(child)
        assert child.parent_id is None


class TestListAndTree:
    def test_tenant_wide_only_by_default(self, db_session: Session, project: Project) -> None:
        create_term(db_session, term="Global")
        create_term(db_session, term="Scoped", project_id=project.id)
        db_session.commit()
        rows = list_terms(db_session)
        names = {r.term for r in rows}
        assert "Global" in names
        assert "Scoped" not in names

    def test_project_view_includes_tenant_wide(self, db_session: Session, project: Project) -> None:
        create_term(db_session, term="Global", tenant_id=project.tenant_id)
        create_term(db_session, term="Local", project_id=project.id)
        db_session.commit()
        rows = list_terms(db_session, project_id=project.id)
        names = {r.term for r in rows}
        assert names == {"Global", "Local"}

    def test_project_view_exclusive(self, db_session: Session, project: Project) -> None:
        create_term(db_session, term="Global")
        create_term(db_session, term="Local", project_id=project.id)
        db_session.commit()
        rows = list_terms(db_session, project_id=project.id, include_tenant_wide=False)
        assert {r.term for r in rows} == {"Local"}

    def test_tree_groups_by_parent(self, db_session: Session) -> None:
        root = create_term(db_session, term="Customer")
        create_term(db_session, term="Active", parent_id=root.id)
        create_term(db_session, term="Churned", parent_id=root.id)
        db_session.commit()
        tree = term_tree(db_session)
        assert len(tree) == 1
        root_node = tree[0]
        assert root_node["term"].term == "Customer"
        child_names = sorted(c["term"].term for c in root_node["children"])
        assert child_names == ["Active", "Churned"]


class TestTenantIsolation:
    def test_tenant_scope_prevents_leak(self, db_session: Session) -> None:
        t_a = uuid.uuid4()
        create_term(db_session, term="A-term", tenant_id=t_a)
        db_session.commit()
        assert list_terms(db_session, tenant_id=None) == []
        assert len(list_terms(db_session, tenant_id=t_a)) == 1
