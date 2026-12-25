"""Integration tests for the project-level relationship type
library."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    CARDINALITY_MANY_TO_ONE,
    CARDINALITY_ONE_TO_MANY,
    CARDINALITY_ONE_TO_ONE,
    ENTITY_TYPE_WILDCARD,
)
from backend.models.projects.projects import Project
from backend.modules.ontology import (
    DuplicateNameError,
    InvalidInferencePolicyError,
    InvalidPropertyError,
    UnknownCardinalityError,
    UnknownEntityTypeError,
    create_relationship_type,
    deprecate_relationship_type,
    list_relationship_types,
    undeprecate_relationship_type,
    update_relationship_type,
)
from backend.tests.integration.ontology.relationship_type_helpers import seed_entity_types

pytestmark = pytest.mark.integration


class TestCreate:
    def test_create_minimal(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(
            db_session, tenant_id=tenant, project_id=project.id, names=["person", "organization"]
        )
        row = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="works_at",
            display_name="Works At",
            from_entity_type="person",
            to_entity_type="organization",
            cardinality=CARDINALITY_MANY_TO_ONE,
        )
        assert row.id is not None
        assert row.from_entity_type == "person"
        assert row.to_entity_type == "organization"
        assert row.cardinality == CARDINALITY_MANY_TO_ONE
        assert row.deprecated_at is None

    def test_create_with_wildcard_endpoints(self, db_session: Session, project: Project) -> None:
        # Wildcards on both sides are valid — matches the
        # "related_to" convention from the existing
        # DEFAULT_RELATIONSHIP_TYPES.
        tenant = uuid.uuid4()
        row = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="related_to",
            display_name="Related To",
            from_entity_type=ENTITY_TYPE_WILDCARD,
            to_entity_type=ENTITY_TYPE_WILDCARD,
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
        assert row.from_entity_type == "*"
        assert row.to_entity_type == "*"

    def test_unknown_from_type_rejected(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(
            db_session, tenant_id=tenant, project_id=project.id, names=["organization"]
        )
        with pytest.raises(UnknownEntityTypeError, match="from_entity_type"):
            create_relationship_type(
                db_session,
                tenant_id=tenant,
                project_id=project.id,
                name="works_at",
                display_name="Works At",
                from_entity_type="person",  # not seeded
                to_entity_type="organization",
                cardinality=CARDINALITY_MANY_TO_ONE,
            )

    def test_unknown_to_type_rejected(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant, project_id=project.id, names=["person"])
        with pytest.raises(UnknownEntityTypeError, match="to_entity_type"):
            create_relationship_type(
                db_session,
                tenant_id=tenant,
                project_id=project.id,
                name="works_at",
                display_name="Works At",
                from_entity_type="person",
                to_entity_type="organization",  # not seeded
                cardinality=CARDINALITY_MANY_TO_ONE,
            )

    def test_unknown_cardinality_rejected(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant, project_id=project.id, names=["person"])
        with pytest.raises(UnknownCardinalityError):
            create_relationship_type(
                db_session,
                tenant_id=tenant,
                project_id=project.id,
                name="related_to",
                display_name="Related",
                from_entity_type="*",
                to_entity_type="*",
                cardinality="bogus",
            )

    def test_invalid_property_rejected(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant, project_id=project.id, names=["person"])
        with pytest.raises(InvalidPropertyError):
            create_relationship_type(
                db_session,
                tenant_id=tenant,
                project_id=project.id,
                name="rel",
                display_name="Rel",
                from_entity_type="*",
                to_entity_type="*",
                cardinality=CARDINALITY_ONE_TO_ONE,
                properties=[{"name": "x", "type": "bogus"}],
            )

    def test_invalid_name_rejected(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        with pytest.raises(InvalidPropertyError):
            create_relationship_type(
                db_session,
                tenant_id=tenant,
                project_id=project.id,
                name="WorksAt",  # camelCase rejected
                display_name="Works At",
                from_entity_type="*",
                to_entity_type="*",
                cardinality=CARDINALITY_ONE_TO_ONE,
            )

    def test_duplicate_per_tenant_rejected(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="related_to",
            display_name="Related",
            from_entity_type="*",
            to_entity_type="*",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
        db_session.commit()
        with pytest.raises(DuplicateNameError):
            create_relationship_type(
                db_session,
                tenant_id=tenant,
                project_id=project.id,
                name="related_to",
                display_name="Related Two",
                from_entity_type="*",
                to_entity_type="*",
                cardinality=CARDINALITY_MANY_TO_MANY,
            )

    def test_create_with_inference_policy_normalizes_defaults(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(
            db_session, tenant_id=tenant, project_id=project.id, names=["person", "organization"]
        )
        row = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="works_at",
            display_name="Works At",
            from_entity_type="person",
            to_entity_type="organization",
            cardinality=CARDINALITY_MANY_TO_ONE,
            inference_enabled=True,
            inference_policy={
                "candidate_limit": "8",
                "confidence_threshold": "0.72",
                "evidence_properties": ["role", "role", "sector"],
                "from_entity_filters": {"status": "active"},
            },
        )

        assert row.inference_enabled is True
        assert row.inference_policy["schema"] == "lodge.relationship_inference_policy.v1"
        assert row.inference_policy["candidate_limit"] == 8
        assert row.inference_policy["endpoint_limit"] is None
        assert row.inference_policy["confidence_threshold"] == 0.72
        assert row.inference_policy["evidence_properties"] == ["role", "sector"]
        assert row.inference_policy["from_entity_filters"] == {"status": "active"}
        assert row.inference_policy["to_entity_filters"] == {}

    def test_inference_policy_rejects_string_auto_accept(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(
            db_session, tenant_id=tenant, project_id=project.id, names=["person", "organization"]
        )

        with pytest.raises(InvalidInferencePolicyError, match="auto_accept"):
            create_relationship_type(
                db_session,
                tenant_id=tenant,
                project_id=project.id,
                name="works_at",
                display_name="Works At",
                from_entity_type="person",
                to_entity_type="organization",
                cardinality=CARDINALITY_MANY_TO_ONE,
                inference_enabled=True,
                inference_policy={
                    "auto_accept": "false",
                    "auto_accept_threshold": 0.9,
                },
            )


class TestEntityReferenceValidation:
    def test_cross_tenant_entity_ref_rejected(self, db_session: Session, project: Project) -> None:
        # Entity types live in tenant A; relationship type tries
        # to reference them from tenant B → rejected.
        a = uuid.uuid4()
        b = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=a, project_id=project.id, names=["person"])
        # In tenant B, "person" doesn't exist.
        with pytest.raises(UnknownEntityTypeError):
            create_relationship_type(
                db_session,
                tenant_id=b,
                project_id=project.id,
                name="works_at",
                display_name="Works At",
                from_entity_type="person",  # only exists in A
                to_entity_type="*",
                cardinality=CARDINALITY_MANY_TO_ONE,
            )

    def test_null_tenant_namespace(self, db_session: Session, project: Project) -> None:
        # NULL-tenant slot has its own entity type library +
        # relationship references resolve within that namespace.
        seed_entity_types(db_session, tenant_id=None, project_id=project.id, names=["org"])  # type: ignore[arg-type]
        row = create_relationship_type(
            db_session,
            tenant_id=None,
            project_id=project.id,
            name="member_of",
            display_name="Member Of",
            from_entity_type="*",
            to_entity_type="org",
            cardinality=CARDINALITY_MANY_TO_ONE,
        )
        assert row.tenant_id is None


class TestUpdate:
    def test_update_validates_new_from_type(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(
            db_session, tenant_id=tenant, project_id=project.id, names=["person", "organization"]
        )
        row = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="works_at",
            display_name="Works At",
            from_entity_type="person",
            to_entity_type="organization",
            cardinality=CARDINALITY_MANY_TO_ONE,
        )
        db_session.commit()
        # Re-pointing to a non-existent type must fail.
        with pytest.raises(UnknownEntityTypeError):
            update_relationship_type(
                db_session,
                type_id=row.id,
                from_entity_type="ghost",
            )

    def test_update_cardinality(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant, project_id=project.id, names=["a"])
        row = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="rel",
            display_name="Rel",
            from_entity_type="a",
            to_entity_type="*",
            cardinality=CARDINALITY_ONE_TO_ONE,
        )
        db_session.commit()
        updated = update_relationship_type(
            db_session,
            type_id=row.id,
            cardinality=CARDINALITY_ONE_TO_MANY,
        )
        assert updated is not None
        assert updated.cardinality == CARDINALITY_ONE_TO_MANY

    def test_update_unknown_returns_none(self, db_session: Session, project: Project) -> None:
        result = update_relationship_type(
            db_session,
            type_id=uuid.uuid4(),
            display_name="Ghost",
        )
        assert result is None

    def test_update_rejects_invalid_inference_policy(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant, project_id=project.id, names=["a"])
        row = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="rel",
            display_name="Rel",
            from_entity_type="a",
            to_entity_type="*",
            cardinality=CARDINALITY_ONE_TO_ONE,
        )
        db_session.commit()

        with pytest.raises(InvalidInferencePolicyError):
            update_relationship_type(
                db_session,
                type_id=row.id,
                inference_policy={"candidate_limit": 0},
            )


class TestDeprecation:
    def test_deprecate_undeprecate_cycle(self, db_session: Session, project: Project) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant, project_id=project.id, names=["a"])
        row = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="rel",
            display_name="Rel",
            from_entity_type="a",
            to_entity_type="*",
            cardinality=CARDINALITY_ONE_TO_ONE,
        )
        db_session.commit()
        deprecated = deprecate_relationship_type(db_session, row.id)
        assert deprecated is not None and deprecated.deprecated_at is not None
        undeprecated = undeprecate_relationship_type(db_session, row.id)
        assert undeprecated is not None and undeprecated.deprecated_at is None

    def test_list_excludes_deprecated_by_default(
        self, db_session: Session, project: Project
    ) -> None:
        tenant = uuid.uuid4()
        seed_entity_types(db_session, tenant_id=tenant, project_id=project.id, names=["a"])
        active = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="active",
            display_name="A",
            from_entity_type="a",
            to_entity_type="*",
            cardinality=CARDINALITY_ONE_TO_ONE,
        )
        retired = create_relationship_type(
            db_session,
            tenant_id=tenant,
            project_id=project.id,
            name="retired",
            display_name="R",
            from_entity_type="a",
            to_entity_type="*",
            cardinality=CARDINALITY_ONE_TO_ONE,
        )
        db_session.commit()
        deprecate_relationship_type(db_session, retired.id)
        db_session.commit()
        rows = list_relationship_types(db_session, tenant_id=tenant, project_id=project.id)
        ids = {r.id for r in rows}
        assert active.id in ids
        assert retired.id not in ids
