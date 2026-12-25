"""The approval preview must not read a restricted property out loud.

An email send operation is **self-sourcing**: its subject, its body and its
recipient addresses are properties of the target entity, named ``subject``,
``body``, ``recipients``, ``recipient_addresses`` and ``recipient_email``. A
canonical property restriction on any of those is therefore a restriction on the
message itself.

``GET /operation-runs/{id}/email-preview`` is gated on ``operation.run.read``,
read grade. The preview reads the target on the caller's governed session, so a
protected value appears only for a reader cleared for it, and any validation
error that could quote it is replaced with one that quotes nothing.

These tests drive ``build_email_preview`` as a real principal on the runtime
role; restrictions are canonical property rules and record tuples. The
entitled-caller control exists so that hiding the draft from everybody could not
satisfy the rest.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session

from backend.api.ontology.operations_email_preview import (
    UNVERIFIABLE_ERROR,
    build_email_preview,
)
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_SECRET_SUBJECT = "Kestrel settlement terms, sealed"
_SECRET_BODY = "The agreed figure is 4.2M and must not circulate."
_SECRET_ADDRESS = "sealed-counsel@example.com"
_OPEN_ADDRESS = "ops@example.com"


@pytest.fixture(autouse=True)
def reader(db_session: Session, project: Project, normal_user: User) -> None:
    """An ordinary member: reads the project, holds no key to a protected value."""
    join_organization(db_session, normal_user, project.tenant_id)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()


def _protect(session: Session, project: Project, target_id: uuid.UUID, *names: str) -> AthleteKeys:
    """A canonical property rule: each named value moves to the protected store."""
    defined = define_dimension(session, project, "sealing", ["counsel"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["counsel"]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session,
            project.id,
            AssetKind.ENTITY,
            target_id,
            uuid.uuid4(),
            dict.fromkeys(names, requirement),
        )
    return defined


@contextmanager
def _as(project: Project, user: User) -> Iterator[AccessPrincipal]:
    principal = AccessPrincipal("user", str(user.id))
    with tenant_scope(project.tenant_id), principal_scope(principal):
        yield principal


def _run(
    session: Session,
    project: Project,
    *,
    properties: dict,
    parameters: dict | None = None,
) -> OntologyOperationRun:
    """An email operation run whose target carries ``properties``."""
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="message_draft",
        canonical_name="Kestrel Draft",
        properties=properties,
    )
    op = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="send_sealed_email",
        name="Send sealed email",
        display_name="Send sealed email",
        target_entity_type="message_draft",
        side_effect_kind="email",
        execution_adapter="email",
        adapter_config={"from_address": "noreply@example.com"},
    )
    session.add_all([target, op])
    session.commit()
    session.refresh(target)
    session.refresh(op)

    run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=op.id,
        target_entity_id=target.id,
        status="pending_approval",
        parameters=parameters or {},
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def _preview(session: Session, project: Project, run: OntologyOperationRun, reader: User) -> dict:
    def _parse_actor(_user):  # the preview only needs a sender identity
        return None

    with _as(project, reader):
        payload = build_email_preview(
            session,
            run=run,
            user=None,  # type: ignore[arg-type]
            parse_actor=_parse_actor,
        )
    assert payload is not None
    return payload


def test_a_restricted_body_is_not_shown_to_an_ordinary_member(
    db_session: Session, project: Project, normal_user: User
) -> None:
    run = _run(
        db_session,
        project,
        properties={
            "subject": _SECRET_SUBJECT,
            "body": _SECRET_BODY,
            "recipient_email": _OPEN_ADDRESS,
        },
    )
    _protect(db_session, project, run.target_entity_id, "subject", "body")

    payload = _preview(db_session, project, run, normal_user)

    assert _SECRET_BODY not in repr(payload), (
        "the preview returned the body of a restricted property to a caller who "
        f"may not read it -- got {payload}"
    )
    assert _SECRET_SUBJECT not in repr(payload)
    assert not payload["subject"]
    assert not payload["body"]


def test_a_restricted_recipient_address_is_not_shown(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """The To list is sourced from a property too, so it carries the same restriction."""
    run = _run(
        db_session,
        project,
        properties={
            "subject": "Open subject",
            "body": "Open body",
            "recipient_addresses": [_SECRET_ADDRESS],
        },
    )
    _protect(db_session, project, run.target_entity_id, "recipient_addresses")

    payload = _preview(db_session, project, run, normal_user)

    assert _SECRET_ADDRESS not in repr(payload), (
        f"who a sealed message is addressed to is as protected as what it says -- got {payload}"
    )
    assert payload["to"] == []
    # The reader's view lacks the addresses, so it cannot judge the send: the
    # preview says so instead of claiming the payload is broken.
    assert payload["recipient_error"] == UNVERIFIABLE_ERROR


def test_an_unreadable_target_yields_no_draft_at_all(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """A record-level restriction hides the entity, so none of its properties may show."""
    run = _run(
        db_session,
        project,
        properties={
            "subject": _SECRET_SUBJECT,
            "body": _SECRET_BODY,
            "recipient_email": _SECRET_ADDRESS,
        },
    )
    defined = define_dimension(db_session, project, "cases", ["sealed"])
    restrict_entity(db_session, defined, run.target_entity_id, "sealed")

    payload = _preview(db_session, project, run, normal_user)

    assert _SECRET_SUBJECT not in repr(payload)
    assert _SECRET_BODY not in repr(payload)
    assert _SECRET_ADDRESS not in repr(payload)
    assert payload["subject"] is None
    assert payload["body"] is None
    assert payload["to"] == []


def test_an_entitled_caller_sees_the_whole_draft(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """The anti-lockout control: this is a gate, not a blanket suppression."""
    run = _run(
        db_session,
        project,
        properties={
            "subject": _SECRET_SUBJECT,
            "body": _SECRET_BODY,
            "recipient_addresses": [_SECRET_ADDRESS],
        },
    )
    defined = _protect(
        db_session, project, run.target_entity_id, "subject", "body", "recipient_addresses"
    )
    with _as(project, normal_user) as principal:
        grant_principal(db_session, defined, principal, "counsel")

    payload = _preview(db_session, project, run, normal_user)

    assert payload["subject"] == _SECRET_SUBJECT
    assert payload["body"] == _SECRET_BODY
    assert payload["to"] == [_SECRET_ADDRESS]
    assert payload["recipient_error"] is None


def test_an_unrestricted_draft_is_previewed_unchanged(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """The common case must not be narrowed by the subtraction."""
    run = _run(
        db_session,
        project,
        properties={
            "subject": "Quarterly summary",
            "body": "Attached.",
            "recipient_addresses": [_OPEN_ADDRESS],
        },
    )

    payload = _preview(db_session, project, run, normal_user)

    assert payload["subject"] == "Quarterly summary"
    assert payload["body"] == "Attached."
    assert payload["to"] == [_OPEN_ADDRESS]
    assert payload["recipient_error"] is None


def test_a_parameter_override_is_not_withheld(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """Only the target's properties carry restrictions; run parameters do not."""
    run = _run(
        db_session,
        project,
        properties={
            "subject": _SECRET_SUBJECT,
            "body": "Open body",
            "recipient_addresses": [_SECRET_ADDRESS],
        },
        parameters={"to": [_OPEN_ADDRESS], "subject": "Operator subject"},
    )
    _protect(db_session, project, run.target_entity_id, "subject", "recipient_addresses")

    payload = _preview(db_session, project, run, normal_user)

    assert payload["to"] == [_OPEN_ADDRESS]
    assert payload["subject"] == "Operator subject"
    assert _SECRET_ADDRESS not in repr(payload)
    assert _SECRET_SUBJECT not in repr(payload)


def test_the_validation_error_does_not_quote_the_restricted_value(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """The error string is a disclosure channel of its own.

    Two of the payload's own errors interpolate the offending value. Keeping the
    real message on a withheld draft would hand back through ``recipient_error``
    exactly what the restriction withheld.
    """
    run = _run(
        db_session,
        project,
        properties={
            "subject": "Open subject",
            "body": "Open body",
            # Not address-shaped, so resolution raises with the value in the text.
            "recipient_email": "SEALED-ROSTER-CODENAME-KESTREL",
        },
    )
    _protect(db_session, project, run.target_entity_id, "recipient_email")

    payload = _preview(db_session, project, run, normal_user)

    assert "KESTREL" not in repr(payload), (
        f"the restricted value came back inside the validation error string -- got {payload}"
    )
    assert payload["recipient_error"] is not None, (
        "the reader must still learn THAT the payload cannot be confirmed"
    )
