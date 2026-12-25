"""Canonical sharing executes under runtime receipts and actual governance leases."""

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.groups import Group, GroupMember
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access import sharing
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context


def _asset(owner, f):
    with Session(owner) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="A shared record",
        )
        session.add(entity)
        session.commit()
        return entity.id


def _state(engine, f, asset):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return sharing.sharing_state(
            session, f.project, "entity", asset, uuid.UUID(f.principal.principal_id)
        )


def _save(engine, f, asset, state, recipients, *, general_access="restricted"):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        result = sharing.update_sharing(
            session,
            f.project,
            "entity",
            asset,
            uuid.UUID(f.principal.principal_id),
            expected_revision=state["revision"],
            general_access=general_access,
            recipients=recipients,
        )
        session.commit()
        return result


def _visible(engine, f, asset):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return (
            session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": asset}) is not None
        )


def _drain(owner, monkeypatch):
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    with principal_scope(None), access_context.scheduler_access_scope():
        return drain(lambda: Session(owner), max_batches=10)


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
@pytest.mark.parametrize("recipient_kind", ["user", "group"])
def test_actual_worker_applies_recipients_and_current_membership(
    engine, owner_engine, access_fixture, monkeypatch, recipient_kind
):
    f = access_fixture
    asset = _asset(owner_engine, f)
    selected = uuid.UUID(f.principal.principal_id)
    group_id = member_id = None
    if recipient_kind == "group":
        with Session(owner_engine) as session:
            group = Group(name=f"Sharing {uuid.uuid4()}", tenant_id=f.tenant)
            session.add(group)
            session.flush()
            member = GroupMember(tenant_id=f.tenant, group_id=group.id, user_id=selected)
            session.add(member)
            session.flush()
            group_id, member_id, selected = group.id, member.id, group.id
            session.commit()
    try:
        initial = _state(engine, f, asset)
        assert not initial["restricted"]
        queued = _save(
            engine,
            f,
            asset,
            initial,
            [{"principal_kind": recipient_kind, "principal_id": str(selected), "role": "viewer"}],
        )
        assert queued["restricted"] and queued["latest_job_id"]
        assert not _visible(engine, f, asset), (
            "Configuration cannot invent an already-applied grant"
        )
        _drain(owner_engine, monkeypatch)
        assert _visible(engine, f, asset), "The actual sharing dispatcher must apply its recipients"
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            job = sharing.sharing_jobs(
                session, f.project, "entity", asset, uuid.UUID(f.principal.principal_id)
            )["jobs"][0]
            assert job["status"] == "succeeded", job
            assert job["processed"] > 0 and "payload" not in job
        if member_id:
            with Session(owner_engine) as session:
                session.execute(text("DELETE FROM group_members WHERE id=:id"), {"id": member_id})
                session.commit()
            assert not _visible(engine, f, asset), "Membership withdrawal is synchronous"
    finally:
        if group_id:
            with Session(owner_engine) as session:
                session.execute(
                    text("DELETE FROM group_members WHERE group_id=:id"), {"id": group_id}
                )
                session.execute(text("DELETE FROM groups WHERE id=:id"), {"id": group_id})
                session.commit()


def test_unsigned_swapped_and_stale_receipts_are_denied(engine, owner_engine, access_fixture):
    f = access_fixture
    asset = _asset(owner_engine, f)
    state = _state(engine, f, asset)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError):
            session.execute(
                text(
                    "SELECT lodge_update_asset_sharing(:p,'entity',:id,:r,'restricted','[]'::jsonb)"
                ),
                {"p": f.project, "id": asset, "r": state["revision"]},
            )
    _save(engine, f, asset, state, [])
    with pytest.raises(DBAPIError):
        _save(engine, f, asset, state, [])
    assert not _visible(engine, f, asset)


def test_removing_sharing_keeps_independent_requirements(
    engine, owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    asset = _asset(owner_engine, f)
    self_recipient = [
        {"principal_kind": "user", "principal_id": f.principal.principal_id, "role": "viewer"}
    ]
    _save(engine, f, asset, _state(engine, f, asset), self_recipient)
    _drain(owner_engine, monkeypatch)
    current = _state(engine, f, asset)
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.first],
        )
        session.execute(
            text(
                "SELECT lodge_set_access_contributions(:p,'direct',:source,"
                "jsonb_build_array(jsonb_build_object('target_kind','entity',"
                "'target_id',CAST(:id AS uuid),'tuple_id',CAST(:r AS uuid))))"
            ),
            {"p": f.project, "source": uuid.uuid4(), "r": requirement, "id": asset},
        )
        session.commit()
    assert _visible(engine, f, asset)
    _save(engine, f, asset, current, [], general_access="project_edit")
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=f.project
        )
        session.commit()
    assert not _visible(engine, f, asset), (
        "Removing recipient restrictions cannot remove another floor"
    )


def test_cancel_rolls_back_unpublished_grants_and_retry_is_scoped(
    engine, owner_engine, access_fixture, monkeypatch
):
    from backend.modules.permissions.data_access import sharing_apply

    f = access_fixture
    asset = _asset(owner_engine, f)
    other = _asset(owner_engine, f)
    queued = _save(
        engine,
        f,
        asset,
        _state(engine, f, asset),
        [{"principal_kind": "user", "principal_id": f.principal.principal_id, "role": "viewer"}],
    )
    job_id = uuid.UUID(queued["latest_job_id"])
    original = sharing_apply.replace_principal_grant_sources
    cancelled = []

    def cancel_during_publication(*args, **kwargs):
        original(*args, **kwargs)
        if cancelled:
            return
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as control:
            assert sharing.control_sharing_job(
                control,
                f.project,
                "entity",
                asset,
                uuid.UUID(f.principal.principal_id),
                job_id,
                "cancel",
            )
            control.commit()
        cancelled.append(True)

    monkeypatch.setattr(sharing_apply, "replace_principal_grant_sources", cancel_during_publication)
    _drain(owner_engine, monkeypatch)
    assert cancelled and not _visible(engine, f, asset)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            sharing.sharing_jobs(
                session, f.project, "entity", asset, uuid.UUID(f.principal.principal_id)
            )["jobs"][0]["status"]
            == "cancelled"
        )
        assert not sharing.control_sharing_job(
            session,
            f.project,
            "entity",
            other,
            uuid.UUID(f.principal.principal_id),
            job_id,
            "retry",
        )
        assert sharing.control_sharing_job(
            session,
            f.project,
            "entity",
            asset,
            uuid.UUID(f.principal.principal_id),
            job_id,
            "retry",
        )
        session.commit()
    monkeypatch.setattr(sharing_apply, "replace_principal_grant_sources", original)
    _drain(owner_engine, monkeypatch)
    assert _visible(engine, f, asset)


def test_receipt_cannot_change_recipients_or_asset(engine, owner_engine, access_fixture):
    import json

    from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction

    f = access_fixture
    asset, other = _asset(owner_engine, f), _asset(owner_engine, f)
    current = _state(engine, f, asset)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        arguments = session.scalar(
            text("SELECT encode(digest(CAST(:j AS jsonb)::text,'sha256'),'hex')"),
            {"j": json.dumps({"general_access": "restricted", "recipients": []})},
        )
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="sharing.write",
            targets=[f"entity:{asset}:{current['revision']}:{arguments}"],
        )
        with pytest.raises(DBAPIError):
            session.execute(
                text(
                    "SELECT lodge_update_asset_sharing("
                    ":p,'entity',:id,:r,'project_edit','[]'::jsonb)"
                ),
                {"p": f.project, "id": asset, "r": current["revision"]},
            )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="sharing.read",
            targets=[f"entity:{asset}"],
        )
        with pytest.raises(DBAPIError):
            session.execute(
                text("SELECT lodge_asset_sharing(:p,'entity',:id)"), {"p": f.project, "id": other}
            )


def test_options_keep_current_organization_and_exact_count(engine, owner_engine, access_fixture):
    from backend.models.access.users import User
    from backend.models.tenants.tenants import Tenant

    f = access_fixture
    asset = _asset(owner_engine, f)
    with Session(owner_engine) as session:
        other_tenant = Tenant(
            name="Foreign organization",
            slug=f"foreign-{uuid.uuid4().hex}",
        )
        session.add(other_tenant)
        session.flush()
        other_tenant_id = other_tenant.id
        stranger = User(
            tenant_id=other_tenant_id,
            email=f"stranger-{uuid.uuid4()}@example.test",
            display_name="Foreign sharing recipient",
        )
        session.add(stranger)
        session.commit()
        stranger_id = stranger.id
    try:
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            result = sharing.sharing_options(
                session,
                f.project,
                "entity",
                asset,
                uuid.UUID(f.principal.principal_id),
                principal_kind="user",
                query="",
                limit=1,
                offset=0,
            )
            assert len(result["options"]) == 1 and result["total"] >= 1
            hidden = sharing.sharing_options(
                session,
                f.project,
                "entity",
                asset,
                uuid.UUID(f.principal.principal_id),
                principal_kind="user",
                query="Foreign sharing recipient",
                limit=100,
                offset=0,
            )
            assert hidden == {"options": [], "total": 0}
    finally:
        with Session(owner_engine) as session:
            session.execute(text("DELETE FROM users WHERE id=:id"), {"id": stranger_id})
            session.execute(text("DELETE FROM tenants WHERE id=:id"), {"id": other_tenant_id})
            session.commit()


def test_revoked_initiator_cannot_publish_queued_recipients(
    engine, owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    asset = _asset(owner_engine, f)
    _save(
        engine,
        f,
        asset,
        _state(engine, f, asset),
        [{"principal_kind": "user", "principal_id": f.principal.principal_id, "role": "viewer"}],
    )
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE users SET is_active=false WHERE id=:id"),
            {"id": uuid.UUID(f.principal.principal_id)},
        )
        session.commit()
    _drain(owner_engine, monkeypatch)
    assert not _visible(engine, f, asset)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_principal_grants WHERE project_id=:p"),
                {"p": f.project},
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.access_sharing_decisions "
                    "WHERE project_id=:p"
                ),
                {"p": f.project},
            )
            == 1
        )
