"""Integration tests for ontology rename + backfill."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.ontology.ontology_migration_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# Endpoints — minimal HTTP coverage; service-layer tests cover semantics.
# ---------------------------------------------------------------------------


class TestEndpoints:
    def test_entity_type_rename_endpoint_200(self, db_session: Session, admin_user: User) -> None:
        create_type_definition(db_session, tenant_id=None, name="person", display_name="P")
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology/migration/entity-type-rename",
            json=_migration_body(
                db_session,
                tenant_id=None,
                old_name="person",
                new_name="researcher",
            ),
        )
        assert res.status_code == 200
        body = res.json()
        assert body["entities_updated"] == 0  # No entities.

    def test_entity_type_rename_endpoint_404(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology/migration/entity-type-rename",
            json=_migration_body(
                db_session,
                tenant_id=None,
                old_name="ghost",
                new_name="phantom",
            ),
        )
        assert res.status_code == 404

    def test_entity_type_rename_endpoint_409(self, db_session: Session, admin_user: User) -> None:
        create_type_definition(db_session, tenant_id=None, name="a", display_name="A")
        create_type_definition(db_session, tenant_id=None, name="b", display_name="B")
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology/migration/entity-type-rename",
            json=_migration_body(db_session, tenant_id=None, old_name="a", new_name="b"),
        )
        assert res.status_code == 409

    def test_entity_type_rename_endpoint_422_invalid_name(
        self, db_session: Session, admin_user: User
    ) -> None:
        create_type_definition(db_session, tenant_id=None, name="person", display_name="P")
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology/migration/entity-type-rename",
            json=_migration_body(
                db_session,
                tenant_id=None,
                old_name="person",
                new_name="Researcher",
            ),
        )
        assert res.status_code == 422

    def test_relationship_type_rename_endpoint_200(
        self, db_session: Session, admin_user: User
    ) -> None:
        create_type_definition(db_session, tenant_id=None, name="p", display_name="P")
        db_session.commit()
        create_relationship_type(
            db_session,
            tenant_id=None,
            name="works_at",
            display_name="W",
            from_entity_type="p",
            to_entity_type="p",
            cardinality="many_to_many",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology/migration/relationship-type-rename",
            json=_migration_body(
                db_session,
                tenant_id=None,
                old_name="works_at",
                new_name="employed_by",
            ),
        )
        assert res.status_code == 200

    def test_property_rename_endpoint_404_property(
        self, db_session: Session, admin_user: User
    ) -> None:
        create_type_definition(
            db_session,
            tenant_id=None,
            name="person",
            display_name="P",
            properties=[{"name": "email", "type": "string", "temporal": False}],
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology/migration/entity-type-property-rename",
            json=_migration_body(
                db_session,
                tenant_id=None,
                type_name="person",
                old_property="phone",
                new_property="cell",
            ),
        )
        assert res.status_code == 404

    def test_cross_tenant_returns_404(self, db_session: Session, admin_user: User) -> None:
        # Type belongs to tenant_a; admin caller has no
        # X-Tenant-Id header so contextvar is None — must 404,
        # not 200.
        tenant_a = uuid.uuid4()
        create_type_definition(db_session, tenant_id=tenant_a, name="a_secret", display_name="X")
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology/migration/entity-type-rename",
            json=_migration_body(
                db_session,
                tenant_id=None,
                old_name="a_secret",
                new_name="renamed",
            ),
        )
        assert res.status_code == 404
