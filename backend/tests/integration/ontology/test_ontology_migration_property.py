"""Integration tests for ontology rename + backfill."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.ontology.ontology_migration_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# rename_entity_type_property — service-layer
# ---------------------------------------------------------------------------


class TestRenameEntityTypeProperty:
    def test_renames_property_and_migrates_jsonb(
        self, db_session: Session, admin_user: User
    ) -> None:
        tenant = uuid.uuid4()
        project = _seed_project(db_session, owner=admin_user)
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[
                {"name": "email", "type": "string", "temporal": False},
                {"name": "role", "type": "string", "temporal": False},
            ],
        )
        db_session.commit()
        a = _seed_entity(
            db_session,
            project_id=project.id,
            tenant_id=tenant,
            canonical_name="Alice",
            properties={"email": "a@x", "role": "lead"},
        )
        b = _seed_entity(
            db_session,
            project_id=project.id,
            tenant_id=tenant,
            canonical_name="Bob",
            properties={"role": "ic"},  # No email — must NOT be touched.
        )
        db_session.commit()
        report = rename_entity_type_property(
            db_session,
            tenant_id=tenant,
            type_name="person",
            old_property="email",
            new_property="contact_email",
        )
        db_session.commit()
        assert report.entities_updated == 1
        db_session.refresh(a)
        db_session.refresh(b)
        assert a.properties == {"contact_email": "a@x", "role": "lead"}
        # Entity without the old key must be untouched.
        assert b.properties == {"role": "ic"}

    def test_renames_declaration(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[{"name": "email", "type": "string", "temporal": False}],
        )
        db_session.commit()
        rename_entity_type_property(
            db_session,
            tenant_id=tenant,
            type_name="person",
            old_property="email",
            new_property="contact_email",
        )
        db_session.commit()
        from backend.modules.ontology import get_type_definition_by_name

        project = _ensure_project(db_session, tenant_id=tenant)
        row = get_type_definition_by_name(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="person",
        )
        assert row is not None
        assert row.properties == [{"name": "contact_email", "type": "string", "temporal": False}]

    def test_property_not_declared_raises(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[{"name": "email", "type": "string", "temporal": False}],
        )
        db_session.commit()
        with pytest.raises(PropertyNotFoundError):
            rename_entity_type_property(
                db_session,
                tenant_id=tenant,
                type_name="person",
                old_property="phone",
                new_property="cell",
            )

    def test_property_collision_409(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[
                {"name": "email", "type": "string", "temporal": False},
                {"name": "contact_email", "type": "string", "temporal": False},
            ],
        )
        db_session.commit()
        with pytest.raises(NameCollisionError):
            rename_entity_type_property(
                db_session,
                tenant_id=tenant,
                type_name="person",
                old_property="email",
                new_property="contact_email",
            )

    def test_idempotent_same_name(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[{"name": "email", "type": "string", "temporal": False}],
        )
        db_session.commit()
        report = rename_entity_type_property(
            db_session,
            tenant_id=tenant,
            type_name="person",
            old_property="email",
            new_property="email",
        )
        assert report.entities_updated == 0

    def test_entity_count_above_cap_aborts(
        self,
        db_session: Session,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # /simplify guardrail: above the cap the rename must
        # refuse so we don't time out mid-walk and leave the
        # type rotated but JSONB partially migrated. Patch the
        # cap to a tiny value so we don't have to seed 10k rows.
        import backend.modules.ontology.migration as mig

        monkeypatch.setattr(mig, "_ENTITY_PROPERTY_RENAME_CAP", 2)
        tenant = uuid.uuid4()
        project = _seed_project(db_session, owner=admin_user)
        create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="P",
            properties=[{"name": "email", "type": "string", "temporal": False}],
        )
        db_session.commit()
        for n in range(3):  # > cap
            _seed_entity(
                db_session,
                project_id=project.id,
                tenant_id=tenant,
                canonical_name=f"E{n}",
                properties={"email": f"e{n}@x"},
            )
        db_session.commit()
        with pytest.raises(EntityCountTooLargeError):
            rename_entity_type_property(
                db_session,
                tenant_id=tenant,
                type_name="person",
                old_property="email",
                new_property="contact_email",
            )
