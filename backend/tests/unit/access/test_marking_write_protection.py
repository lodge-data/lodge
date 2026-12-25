"""Writing what you cannot read is a bypass, and protected properties are no exception.

The read side withholds a protected property (row-level security keeps its value
in the policed protected-value store). A form field the reader cannot see is a
CLIENT hint: the PATCH endpoint is reachable directly. So the write gate asks the
same canonical requirements server-side, for the caller's own principal:

* **Disclosure by probe.** Accepted or rejected, the write path would otherwise
  answer a question the read path refuses.
* **Destruction.** A surface that prefills a form from a filtered read hands the
  caller nothing for the field; submitting a value would overwrite the real one.

``require_profile_write`` is the gate every profile edit, dated value and
operation write-back goes through.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_profiles.service import require_profile_write
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.operation_gate import OperationRefused
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
)

pytestmark = pytest.mark.unit


def _entity(db_session: Session, project: Project, **props: object) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        canonical_name="Jane Roe",
        entity_type="person",
        properties=props,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _protect(db_session: Session, defined: AthleteKeys, entity: Entity, *names: str) -> None:
    """A read requirement on the named properties: their values leave the record."""
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["cleared"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            entity.project_id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {name: requirement for name in names},
        )


def _write(db_session: Session, project: Project, user: User | None, entity: Entity, names):
    principal = AccessPrincipal("user", str(user.id)) if user is not None else None
    with tenant_scope(project.tenant_id), principal_scope(principal):
        require_profile_write(db_session, entity, names)


def _public_value(db_session: Session, entity: Entity, name: str) -> Mapping | None:
    return db_session.execute(
        text("SELECT properties::jsonb -> :name FROM entities WHERE id = :id"),
        {"name": name, "id": entity.id},
    ).scalar()


@pytest.fixture
def normal_user(db_session: Session, project: Project) -> User:
    """A member of the project's tenant: write admission requires a current principal."""
    user = User(
        tenant_id=project.tenant_id,
        email=f"writer-{uuid.uuid4().hex}@example.test",
        display_name="Writer",
        hashed_password="x",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    add_member(
        db_session,
        project_id=project.id,
        user_id=user.id,
        role="editor",
        added_by=project.owner_id,
    )
    return user


@pytest.fixture
def defined(db_session: Session, project: Project) -> AthleteKeys:
    return define_dimension(db_session, project, "clearance", ["cleared", "writer"])


class TestAProtectedPropertyCannotBeWrittenByAnUnclearedCaller:
    def test_the_write_is_refused(
        self, db_session: Session, project: Project, normal_user: User, defined: AthleteKeys
    ) -> None:
        entity = _entity(db_session, project, ssn="123-45-6789", city="Madison")
        _protect(db_session, defined, entity, "ssn")
        assert _public_value(db_session, entity, "ssn") is None, "value moved out of the row"

        with pytest.raises(OperationRefused):
            _write(db_session, project, normal_user, entity, ["ssn"])

    def test_the_refusal_names_the_field_but_neither_the_mechanism_nor_the_value(
        self, db_session: Session, project: Project, normal_user: User, defined: AthleteKeys
    ) -> None:
        """A read-protected field and a write-only restriction refuse identically."""
        protected = _entity(db_session, project, ssn="123-45-6789")
        _protect(db_session, defined, protected, "ssn")
        write_only = _entity(db_session, project, ssn="123-45-6789")
        restrict_operation(
            db_session, defined, "entity", write_only.id, "write", "writer", property_name="ssn"
        )

        with pytest.raises(OperationRefused) as read_refusal:
            _write(db_session, project, normal_user, protected, ["ssn"])
        with pytest.raises(OperationRefused) as write_refusal:
            _write(db_session, project, normal_user, write_only, ["ssn"])

        assert str(read_refusal.value) == str(write_refusal.value)
        assert "123-45-6789" not in str(read_refusal.value)
        # The caller submitted this name, so repeating it discloses nothing.
        assert str(read_refusal.value) == "You cannot edit these fields: ssn"

    def test_a_write_only_restriction_leaves_the_value_readable(
        self, db_session: Session, project: Project, normal_user: User, defined: AthleteKeys
    ) -> None:
        entity = _entity(db_session, project, ssn="123-45-6789", city="Madison")
        restrict_operation(
            db_session, defined, "entity", entity.id, "write", "writer", property_name="ssn"
        )
        principal = AccessPrincipal("user", str(normal_user.id))
        with tenant_scope(project.tenant_id), principal_scope(principal):
            assert _public_value(db_session, entity, "ssn") == "123-45-6789"
        with pytest.raises(OperationRefused):
            _write(db_session, project, normal_user, entity, ["ssn"])
        _write(db_session, project, normal_user, entity, ["city"])

    def test_an_unreadable_value_refuses_only_edits_that_name_it(
        self, db_session: Session, project: Project, normal_user: User, defined: AthleteKeys
    ) -> None:
        """The gate consults only the properties an edit names.

        Editing an unrelated field of a record holding a value the caller cannot
        read is admitted here; the edit must then patch only admitted fields and
        preserve the hidden value. Naming the protected property is refused.
        """
        entity = _entity(db_session, project, ssn="123-45-6789", city="Madison")
        _protect(db_session, defined, entity, "ssn")

        _write(db_session, project, normal_user, entity, ["city"])
        with pytest.raises(OperationRefused):
            _write(db_session, project, normal_user, entity, ["ssn", "city"])

    def test_a_cleared_caller_may_write_it(
        self, db_session: Session, project: Project, normal_user: User, defined: AthleteKeys
    ) -> None:
        """The second control: clearance restores the write, so this is not a ban."""
        entity = _entity(db_session, project, ssn="123-45-6789")
        _protect(db_session, defined, entity, "ssn")
        grant_principal(
            db_session, defined, AccessPrincipal("user", str(normal_user.id)), "cleared"
        )

        _write(db_session, project, normal_user, entity, ["ssn"])

    def test_an_unattributed_writer_is_refused(
        self, db_session: Session, project: Project, defined: AthleteKeys
    ) -> None:
        """A transaction with no principal holds no grant, exactly as on the read side.

        A run with no resolvable human must not be a way to overwrite a protected
        field. Only ``authority="system"`` skips the gate, and only where no human
        authorized anything.
        """
        entity = _entity(db_session, project, ssn="123-45-6789")

        with pytest.raises(OperationRefused):
            _write(db_session, project, None, entity, ["ssn"])
