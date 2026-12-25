"""Plan limits hold under concurrent additions, each on its own connection and transaction.

The capacity checks count, then the caller inserts. Without a lock every
concurrent caller sees the same count and all of them pass. These tests open
real concurrent transactions (not the shared rollback session), widen the
window between the check and the insert, and assert the limit still holds.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.enterprise.api.admin_invitations import _ensure_invitation_seat
from backend.models.access.invitations import PendingUserInvitation
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.limits import (
    TenantLimitExceededError,
    ensure_tenant_project_capacity,
    ensure_tenant_user_capacity,
)

pytestmark = pytest.mark.integration

ATTEMPTS = 6


@pytest.fixture
def capped_tenant(owner_engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    """A committed Starter organization (5 users, 3 projects) with one admin, removed afterwards."""
    tenant_id, owner_id = uuid.uuid4(), uuid.uuid4()
    suffix = uuid.uuid4().hex[:8]
    with Session(owner_engine) as session:
        session.add(
            Tenant(
                id=tenant_id,
                name=f"Race {suffix}",
                slug=f"race-{suffix}",
                plan="starter",
                settings_json={"max_users": 5, "max_projects": 3},
            )
        )
        session.flush()
        session.add(
            User(
                id=owner_id,
                email=f"race-owner-{suffix}@test.local",
                display_name="Owner",
                tenant_id=tenant_id,
                is_active=True,
            )
        )
        session.commit()
    try:
        yield tenant_id, owner_id
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM pending_user_invitations WHERE tenant_id = :t"), {"t": tenant_id}
            )
            connection.execute(text("DELETE FROM projects WHERE tenant_id = :t"), {"t": tenant_id})
            connection.execute(text("DELETE FROM users WHERE tenant_id = :t"), {"t": tenant_id})
            connection.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})


def _race(owner_engine: Engine, add: Callable[[Session], None]) -> int:
    """Run ``ATTEMPTS`` concurrent check-then-insert transactions; return how many committed."""
    barrier = threading.Barrier(ATTEMPTS)

    def attempt() -> bool:
        with Session(owner_engine) as session:
            barrier.wait()
            try:
                add(session)
            except (TenantLimitExceededError, HTTPException):
                session.rollback()
                return False
            session.commit()
            return True

    with ThreadPoolExecutor(max_workers=ATTEMPTS) as pool:
        return sum(pool.map(lambda _: attempt(), range(ATTEMPTS)))


def _count(owner_engine: Engine, table: str, tenant_id: uuid.UUID) -> int:
    with owner_engine.connect() as connection:
        return int(
            connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"), {"t": tenant_id}
            ).scalar_one()
        )


def test_concurrent_project_creates_never_pass_the_project_limit(
    owner_engine: Engine, capped_tenant: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tenant_id, owner_id = capped_tenant

    def create_project(session: Session) -> None:
        ensure_tenant_project_capacity(session, tenant_id)
        time.sleep(0.05)  # Every racer has counted before any inserts without the lock.
        session.add(
            Project(name=f"Race {uuid.uuid4().hex[:6]}", owner_id=owner_id, tenant_id=tenant_id)
        )
        session.flush()

    created = _race(owner_engine, create_project)

    assert created == 3
    assert _count(owner_engine, "projects", tenant_id) == 3


def test_concurrent_user_adds_never_pass_the_user_limit(
    owner_engine: Engine, capped_tenant: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tenant_id, _owner_id = capped_tenant

    def add_user(session: Session) -> None:
        ensure_tenant_user_capacity(session, tenant_id)
        time.sleep(0.05)
        session.add(
            User(
                email=f"race-{uuid.uuid4().hex[:8]}@test.local",
                display_name="Racer",
                tenant_id=tenant_id,
                is_active=True,
            )
        )
        session.flush()

    added = _race(owner_engine, add_user)

    assert added == 4
    assert _count(owner_engine, "users", tenant_id) == 5


def test_concurrent_invitations_never_hold_more_seats_than_the_user_limit(
    owner_engine: Engine, capped_tenant: tuple[uuid.UUID, uuid.UUID]
) -> None:
    tenant_id, owner_id = capped_tenant

    def invite(session: Session) -> None:
        _ensure_invitation_seat(session, tenant_id)
        time.sleep(0.05)
        session.add(
            PendingUserInvitation(
                email=f"invite-{uuid.uuid4().hex[:8]}@test.local",
                tenant_id=tenant_id,
                invited_by_user_id=owner_id,
                invited_by_email="race-owner@test.local",
            )
        )
        session.flush()

    invited = _race(owner_engine, invite)

    assert invited == 4
    assert _count(owner_engine, "pending_user_invitations", tenant_id) == 4
