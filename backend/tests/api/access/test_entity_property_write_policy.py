"""Writing a property you may not read is refused at the write front door.

Read and write were separate questions, and only the read one used to be asked.
An editor could therefore overwrite a value the same request would refuse to show
them. That is a bypass in two directions:

- **Disclosure by probe.** Accepted-or-rejected, changed-or-unchanged: the write
  path answers questions about a value the read path declines to answer.
- **Destruction.** A surface that prefills a form from a filtered read hands the
  caller nothing for the field, and submitting a value saves it over the real one.

The guard lives in ``update_entity_profile_overrides``, the front door for manual
property edits, and in ``apply_action_writeback`` for governed operation effects.
``authority="principal"`` asks the canonical ``write`` operation for the
transaction's principal on the record and every edited property;
``authority="system"`` is Lodge applying a decision authorized elsewhere, such as
an approved graph-fact proposal.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_profiles.service import (
    update_entity_profile_overrides,
)
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.operation_gate import OperationRefused
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_SECRET = "The agreed figure is 4.2M."


@pytest.fixture
def editor(db_session: Session, project: Project) -> User:
    user = User(
        tenant_id=project.tenant_id,
        email=f"editor-{uuid.uuid4().hex}@example.test",
        display_name="Editor",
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
    return define_dimension(db_session, project, "sealing", ["sealed"])


def _entity(session: Session, project: Project, *, properties: dict) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="message_draft",
        canonical_name="Kestrel Draft",
        properties=properties,
    )
    session.add(row)
    session.flush()
    return row


def _protect(session: Session, defined: AthleteKeys, entity: Entity, *names: str) -> None:
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["sealed"]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session,
            entity.project_id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {name: requirement for name in names},
        )
    # A protected value leaves the record row; reload it as a reader would.
    session.refresh(entity)


def _stored(session: Session, entity: Entity, name: str) -> object:
    """The complete stored value, public or protected, read as the schema owner."""
    with owner_role(session):
        return session.execute(
            text(
                "SELECT coalesce((SELECT value FROM entity_restricted_properties "
                "WHERE entity_id = :id AND property_name = :name), "
                "(SELECT properties::jsonb -> :name FROM entities WHERE id = :id)) #>> '{}'"
            ),
            {"id": entity.id, "name": name},
        ).scalar()


@contextmanager
def _as(project: Project, user: User) -> Iterator[None]:
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        yield


def test_a_protected_property_cannot_be_overwritten(
    db_session: Session, project: Project, editor: User, defined: AthleteKeys
) -> None:
    entity = _entity(db_session, project, properties={"body": _SECRET, "subject": "Open"})
    _protect(db_session, defined, entity, "body")

    with _as(project, editor), pytest.raises(OperationRefused):
        update_entity_profile_overrides(
            db_session,
            entity,
            actor_id=None,
            authority="principal",
            properties={"body": "overwritten"},
        )
    assert _stored(db_session, entity, "body") == _SECRET, "the real value survives"


def test_a_record_the_caller_cannot_read_cannot_be_edited_at_all(
    db_session: Session, project: Project, editor: User, defined: AthleteKeys
) -> None:
    """A record-level requirement covers every property, including unnamed ones."""
    entity = _entity(db_session, project, properties={"body": _SECRET, "subject": "Open"})
    restrict_record(db_session, defined, "entities", entity.id, "sealed")

    with _as(project, editor), pytest.raises(OperationRefused):
        update_entity_profile_overrides(
            db_session,
            entity,
            actor_id=None,
            authority="principal",
            properties={"subject": "Edited"},
        )


def test_the_display_name_of_a_hidden_record_cannot_be_rewritten(
    db_session: Session, project: Project, editor: User, defined: AthleteKeys
) -> None:
    """The label is a record field: the record's requirement withholds it on read."""
    entity = _entity(db_session, project, properties={"body": _SECRET})
    restrict_record(db_session, defined, "entities", entity.id, "sealed")

    with _as(project, editor), pytest.raises(OperationRefused):
        update_entity_profile_overrides(
            db_session,
            entity,
            actor_id=None,
            authority="principal",
            display_name="Renamed By Someone Who Cannot See It",
        )


def test_a_cleared_caller_edits_the_unprotected_property_alongside(
    db_session: Session, project: Project, editor: User, defined: AthleteKeys
) -> None:
    """The anti-lockout control: this is a gate, not a freeze."""
    entity = _entity(db_session, project, properties={"body": _SECRET, "subject": "Open"})
    _protect(db_session, defined, entity, "body")
    grant_principal(db_session, defined, AccessPrincipal("user", str(editor.id)), "sealed")

    with _as(project, editor):
        update_entity_profile_overrides(
            db_session,
            entity,
            actor_id=None,
            authority="principal",
            properties={"subject": "Edited"},
        )
        db_session.flush()

    assert _stored(db_session, entity, "subject") == "Edited"
    assert _stored(db_session, entity, "body") == _SECRET


def test_an_entitled_caller_may_write_the_protected_property(
    db_session: Session, project: Project, editor: User, defined: AthleteKeys
) -> None:
    """Whoever may read it may edit it; the guard tracks entitlement, not a freeze."""
    entity = _entity(db_session, project, properties={"body": _SECRET})
    _protect(db_session, defined, entity, "body")
    grant_principal(db_session, defined, AccessPrincipal("user", str(editor.id)), "sealed")

    with _as(project, editor):
        update_entity_profile_overrides(
            db_session,
            entity,
            actor_id=None,
            authority="principal",
            properties={"body": "Revised figure."},
        )
        db_session.flush()

    assert _stored(db_session, entity, "body") == "Revised figure."


def test_a_record_with_no_restriction_is_unaffected(
    db_session: Session, project: Project, editor: User
) -> None:
    """The common case must not be narrowed by the guard."""
    entity = _entity(db_session, project, properties={"subject": "Open", "body": "Plain"})

    with _as(project, editor):
        update_entity_profile_overrides(
            db_session,
            entity,
            actor_id=None,
            authority="principal",
            properties={"body": "Edited"},
        )
        db_session.flush()

    assert _stored(db_session, entity, "body") == "Edited"


def test_system_authority_still_writes_a_protected_property(
    db_session: Session, project: Project, defined: AthleteKeys
) -> None:
    """Applying an approved proposal is not a person reading.

    Lodge acts with the authority of the decision that was already approved, not
    with the authority of whoever is looking. Removing this would break
    graph-fact application for exactly the records that most need reviewing.
    """
    entity = _entity(db_session, project, properties={"body": _SECRET})
    _protect(db_session, defined, entity, "body")

    # Background appliers run in the reviewed system scope. A signed-in person who
    # cannot read the whole record may not rebuild its shared profile.
    with branch_worker_scope(db_session):
        update_entity_profile_overrides(
            db_session,
            entity,
            actor_id=None,
            authority="system",
            properties={"body": "Applied by an approved proposal."},
        )
        db_session.flush()

    assert _stored(db_session, entity, "body") == "Applied by an approved proposal."
