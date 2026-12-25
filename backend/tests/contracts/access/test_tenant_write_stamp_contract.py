"""Sacred contract: tenant-scoped writes inherit the ambient tenant.

Tenant reads are scoped by ``WHERE tenant_id = <uuid>``, so a row written
with ``tenant_id = NULL`` under a multi-tenant request is invisible to the
caller's own reads — the "data not persisting" failure mode. The mapper-level
``before_insert`` hook on :class:`TenantMixin` closes that by copying the
ambient request tenant onto any insert that omits ``tenant_id``.

These tests pin the invariants that make that safe and sufficient:

1. A missing ``tenant_id`` is filled from the ambient scope.
2. An explicit ``tenant_id`` is never overwritten (system-administrator
   writes for a tenant, parent-derived worker writes, and the deliberate
   global-NULL rows all rely on this). A tenant-scoped caller's explicit write
   for another tenant is refused by row security, never rebound.
3. No ambient scope leaves the row NULL rather than raising — single-tenant
   installs, legacy rows, and test fixtures depend on NULL staying legal.

The worker-side counterpart (resetting scope between messages so tenant A's
job cannot leak into tenant B's) is pinned at the bottom.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project

pytestmark = pytest.mark.contract

TENANT_A = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
TENANT_B = uuid.UUID("bbbbbbbb-0000-4000-8000-000000000001")


def _owner(db_session: Session) -> User:
    user = User(id=uuid.uuid4(), email=f"{uuid.uuid4().hex}@stamp.test", display_name="Owner")
    db_session.add(user)
    db_session.flush()
    return user


def _project(db_session: Session, owner: User) -> Project:
    project = Project(name="Parent project", owner_id=owner.id, tenant_id=TENANT_A)
    db_session.add(project)
    db_session.flush()
    return project


def _entity(project: Project, **overrides: object) -> Entity:
    fields: dict[str, object] = {
        "id": uuid.uuid4(),
        "project_id": project.id,
        "entity_type": "person",
        "canonical_name": "Ambient Test",
    }
    fields.update(overrides)
    return Entity(**fields)  # type: ignore[arg-type]


def test_insert_without_tenant_inherits_ambient_scope(db_session: Session) -> None:
    project = _project(db_session, _owner(db_session))
    with tenant_scope(TENANT_A):
        entity = _entity(project)
        db_session.add(entity)
        db_session.flush()
    assert entity.tenant_id == TENANT_A


def test_explicit_tenant_is_never_overwritten(db_session: Session) -> None:
    project = _project(db_session, _owner(db_session))
    # A system administrator (no ambient scope) writing for a tenant: the
    # explicit value stands.
    entity = _entity(project, tenant_id=TENANT_B)
    db_session.add(entity)
    db_session.flush()
    assert entity.tenant_id == TENANT_B

    # Ambient scope is A but the row was explicitly stamped B. The hook must
    # still defer to the explicit value rather than silently rebind the row to
    # the caller's tenant; row security then refuses the cross-tenant write
    # outright.
    with tenant_scope(TENANT_A):
        foreign = _entity(project, tenant_id=TENANT_B)
        with pytest.raises(DBAPIError, match="row-level security"):
            with db_session.begin_nested():
                db_session.add(foreign)
                db_session.flush()
    assert foreign.tenant_id == TENANT_B


def test_insert_without_scope_stays_null(db_session: Session) -> None:
    project = _project(db_session, _owner(db_session))
    # No tenant_scope wrapper: the contextvar is None. A NULL tenant is a
    # supported state (single-tenant / legacy), so the insert must succeed
    # with NULL rather than raise or be stamped.
    entity = _entity(project)
    db_session.add(entity)
    db_session.flush()
    assert entity.tenant_id is None


def test_cascade_style_insert_is_stamped(db_session: Session) -> None:
    owner = _owner(db_session)
    # A project created under scope with no explicit tenant inherits it,
    # exercising the same before_insert path that relationship cascades use.
    with tenant_scope(TENANT_A):
        project = Project(name="Ambient project", owner_id=owner.id)
        db_session.add(project)
        db_session.flush()
    assert project.tenant_id == TENANT_A


def test_stamp_hook_is_registered_on_tenant_mixin() -> None:
    from sqlalchemy import event

    from backend.models.base import TenantMixin, _stamp_tenant_from_scope

    # ``propagate=True`` is what makes the hook fire for every subclass; if a
    # refactor drops the listener or the propagate flag, every TenantMixin
    # model silently regresses to NULL-on-omission.
    assert event.contains(TenantMixin, "before_insert", _stamp_tenant_from_scope)


def test_worker_broker_propagates_and_resets_tenant_between_messages() -> None:
    # Worker threads are long-lived and reuse one contextvar across jobs.
    # Without a reset between messages, a scope set while handling tenant A's
    # job would leak into tenant B's next job on the same thread.
    from backend.workers import TenantContextMiddleware, broker

    assert any(isinstance(mw, TenantContextMiddleware) for mw in broker.middleware), (
        "worker broker must propagate and reset tenant scope between messages"
    )
