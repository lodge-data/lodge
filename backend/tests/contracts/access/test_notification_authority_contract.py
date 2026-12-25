"""Notification interest never grants access; authority is current at disclosure."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.communications.notifications import Notification, notification_event_fields
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.members import ProjectMember
from backend.modules.assets import AssetKind
from backend.modules.notifications import (
    count_unread,
    create_subscription,
    dispatch_event_now,
    list_inbox,
    mark_all_read,
    mark_read,
)
from backend.modules.notifications.access import RecipientAccess
from backend.modules.notifications.email import _pending_notifications_for_user
from backend.modules.notifications.subscriptions import verb_matches_patterns
from backend.modules.ontology.status.events import (
    emit_ontology_status_event,
    ensure_default_ontology_admin_subscriptions,
)
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_record,
)

pytestmark = pytest.mark.contract


def grant(session, project, user, admin, key="viewer"):
    user.tenant_id = project.tenant_id
    session.add(user)
    row = ProjectMember(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        role_id=role_id_for_key(session, key=key, tenant_id=project.tenant_id),
        added_by=admin.id,
    )
    session.add(row)
    session.commit()
    return row


def event(session, project, verb="asset.tag.added", **kwargs):
    row = DomainEvent(tenant_id=project.tenant_id, project_id=project.id, verb=verb, **kwargs)
    session.add(row)
    session.commit()
    return row


def deliver(session, user, source, channel="in_app"):
    row = Notification(**notification_event_fields(source), user_id=user.id, delivery=channel)
    session.add(row)
    session.commit()
    return row


def test_revocation_closes_dispatch_inbox_count_and_read_state(
    db_session,
    project,
    normal_user,
    admin_user,
    user_client,
):
    create_subscription(
        db_session, user_id=normal_user.id, project_id=project.id, delivery="in_app"
    )
    source = event(db_session, project)
    assert dispatch_event_now(db_session, source) == 0
    member = grant(db_session, project, normal_user, admin_user)
    assert dispatch_event_now(db_session, source) == 1
    db_session.commit()
    row = list_inbox(db_session, normal_user.id)[0]
    assert user_client.get("/api/notifications/unread-count").json() == {"unread_count": 1}
    db_session.delete(member)
    db_session.commit()
    assert user_client.get("/api/notifications").json() == {"notifications": [], "unread_count": 0}
    assert user_client.get("/api/notifications/unread-count").json() == {"unread_count": 0}
    assert mark_read(db_session, normal_user.id, [row.id]) == 0
    assert mark_all_read(db_session, normal_user.id) == 0
    assert dispatch_event_now(db_session, event(db_session, project)) == 0
    db_session.refresh(row)
    assert row.read_at is None  # Retained audit record, never deleted to hide denial.


def test_scoped_key_and_inactive_account_cannot_read_stored_inbox(
    db_session,
    project,
    normal_user,
    admin_user,
):
    grant(db_session, project, normal_user, admin_user)
    deliver(db_session, normal_user, event(db_session, project))
    user = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
        granted_project_ids=[],
    )
    assert count_unread(db_session, normal_user.id, user=user) == 0
    normal_user.is_active = False
    db_session.add(normal_user)
    db_session.commit()
    assert count_unread(db_session, normal_user.id) == 0


def test_role_demotion_hides_actionable_admin_payloads(
    db_session,
    project,
    normal_user,
    admin_user,
):
    member = grant(db_session, project, normal_user, admin_user, "admin")
    source = event(
        db_session, project, "ontology.contract_incomplete", payload={"message": "private"}
    )
    deliver(db_session, normal_user, source)
    assert count_unread(db_session, normal_user.id) == 1
    member.role_id = role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id)
    db_session.add(member)
    db_session.commit()
    assert count_unread(db_session, normal_user.id) == 0
    assert not RecipientAccess(db_session, normal_user.id).allows_row(source)


def test_pending_delivery_rechecks_revocation(
    db_session, session_factory, project, normal_user, admin_user, writer_api
):
    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.models.connectors.configs import ConnectorConfig
    from backend.modules.notifications.slack import dispatch_slack

    member = grant(db_session, project, normal_user, admin_user)
    source = event(db_session, project)
    deliver(db_session, normal_user, source, "email")
    deliver(db_session, normal_user, source, "slack")
    db_session.add(
        ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="slack",
            display_name="Slack",
            config_json={"workspace_id": "TFREE", "channel_ids": ["C1A"]},
            credentials_encrypted=encrypt_credentials({"access_token": "xoxb-test"}),
            status="active",
        )
    )
    db_session.commit()
    assert len(_pending_notifications_for_user(db_session, normal_user.id, 20)) == 1
    db_session.delete(member)
    db_session.commit()
    assert _pending_notifications_for_user(db_session, normal_user.id, 20) == []
    result = dispatch_slack(db_session, session_factory=session_factory)
    assert result.succeeded == 0
    assert writer_api.requests == []


def test_defaults_do_not_notify_success_or_overwrite_preferences(
    db_session,
    project,
    admin_user,
):
    assert not verb_matches_patterns("ontology.tabular.materialized", {"include": ["ontology.*"]})
    assert verb_matches_patterns("ontology.contract_incomplete", {"include": ["ontology.*"]})
    assert verb_matches_patterns(
        "ontology.tabular.materialized", {"include": ["ontology.tabular.materialized"]}
    )
    sub = create_subscription(
        db_session,
        user_id=admin_user.id,
        project_id=project.id,
        delivery="in_app",
        verb_patterns={"include": ["comment.*"]},
    )
    ensure_default_ontology_admin_subscriptions(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    assert sub.verb_patterns == {"include": ["comment.*"]}


def test_unchanged_status_does_not_refill_inbox_after_thirty_minutes(
    db_session,
    project,
    admin_user,
):
    args = dict(
        tenant_id=project.tenant_id,
        project_id=project.id,
        verb="ontology.contract_incomplete",
        asset_kind="datatable",
        asset_id=uuid.uuid4(),
        title="Review required",
        message="Missing mapping",
        severity="warning",
    )
    first = emit_ontology_status_event(db_session, **args)
    assert first is not None
    first.emitted_at = utcnow() - timedelta(days=1)
    db_session.add(first)
    db_session.commit()
    assert emit_ontology_status_event(db_session, **args) is None
    from backend.models.knowledge.ontology_projections import OntologyProjectionRun

    db_session.add(
        OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=args["asset_id"],
            projector_id="test",
            write_scope="test",
            trigger_kind="manual",
            status="completed",
            completed_at=utcnow(),
        )
    )
    db_session.commit()
    assert emit_ontology_status_event(db_session, **args) is not None
    assert (
        emit_ontology_status_event(db_session, **{**args, "message": "Different blocker"})
        is not None
    )


def test_other_tenant_scope_is_denied_even_with_stored_delivery(
    db_session,
    project,
    normal_user,
    admin_user,
):
    grant(db_session, project, normal_user, admin_user)
    policy = RecipientAccess(db_session, normal_user.id)
    assert not policy.allows(uuid.uuid4(), project.id, None, None, "asset.tag.added")


def test_group_role_recipient_loses_inbox_on_group_removal(
    db_session,
    project,
    normal_user,
    admin_user,
):
    from backend.models.access.groups import Group, GroupMember, ProjectGroupMember

    group = Group(tenant_id=project.tenant_id, name="Notification readers")
    db_session.add(group)
    db_session.flush()
    membership = GroupMember(group_id=group.id, user_id=normal_user.id, tenant_id=project.tenant_id)
    db_session.add_all(
        [
            membership,
            ProjectGroupMember(
                tenant_id=project.tenant_id,
                group_id=group.id,
                project_id=project.id,
                role_id=role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id),
                added_by=admin_user.id,
            ),
        ]
    )
    db_session.commit()
    deliver(db_session, normal_user, event(db_session, project))
    assert count_unread(db_session, normal_user.id) == 1
    db_session.delete(membership)
    db_session.commit()
    assert count_unread(db_session, normal_user.id) == 0


def test_custom_role_requires_content_authority(db_session, project, normal_user, admin_user):
    from backend.models.access.role_definitions import RoleDefinition

    role = RoleDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="notice-reader",
        name="Notice reader",
        capabilities=["project.read", "asset.read.metadata"],
        grants_project_read=True,
    )
    db_session.add(role)
    db_session.flush()
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            role_id=role.id,
            added_by=admin_user.id,
        )
    )
    db_session.commit()
    deliver(db_session, normal_user, event(db_session, project))
    assert count_unread(db_session, normal_user.id) == 0
    role.capabilities = [*role.capabilities, "asset.read.content"]
    db_session.add(role)
    db_session.commit()
    assert count_unread(db_session, normal_user.id) == 1
    for verb in ("project.member.added", "project.access_request.created"):
        assert not RecipientAccess(db_session, normal_user.id).allows_row(
            event(db_session, project, verb)
        )
    role.capabilities = [*role.capabilities, "project.member.read", "project.member.manage"]
    db_session.add(role)
    db_session.commit()
    for verb in ("project.member.added", "project.access_request.created"):
        assert RecipientAccess(db_session, normal_user.id).allows_row(
            event(db_session, project, verb)
        )


def _document(session, project, title="Notification source"):
    from backend.models.documents.documents import Document

    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"{title}.txt",
    )
    session.add(document)
    session.flush()
    session.expunge(document)
    session.commit()
    return document


def test_restricted_assets_do_not_leak_through_badges_or_paginated_inbox(
    db_session,
    project,
    normal_user,
    admin_user,
    user_client,
):
    grant(db_session, project, normal_user, admin_user)
    visible = deliver(db_session, normal_user, event(db_session, project))
    document = _document(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "documents", document.id, "staff")
    db_session.commit()
    restricted = deliver(
        db_session,
        normal_user,
        event(db_session, project, asset_kind="document", asset_id=document.id),
    )
    body = user_client.get("/api/notifications?limit=1").json()
    assert body["unread_count"] == 1
    assert [n["id"] for n in body["notifications"]] == [str(visible.id)]

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    body = user_client.get("/api/notifications?limit=1").json()
    assert body["unread_count"] == 2
    assert [n["id"] for n in body["notifications"]] == [str(restricted.id)]


def test_classified_notification_is_hidden_even_from_admin(db_session, project, admin_user):
    document = _document(db_session, project)
    source = event(db_session, project, asset_kind="document", asset_id=document.id)
    deliver(db_session, admin_user, source)
    assert count_unread(db_session, admin_user.id) == 1
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_record(db_session, defined, "documents", document.id, "secret")
    db_session.commit()
    assert count_unread(db_session, admin_user.id) == 0
    assert not RecipientAccess(db_session, admin_user.id).allows_row(source)

    grant_principal(db_session, defined, AccessPrincipal("user", str(admin_user.id)), "secret")
    db_session.commit()
    assert count_unread(db_session, admin_user.id) == 1
    assert RecipientAccess(db_session, admin_user.id).allows_row(source)


def test_restricted_property_cannot_leak_in_stored_payload(
    db_session,
    project,
    normal_user,
    admin_user,
):
    from backend.models.knowledge.entities import Entity

    grant(db_session, project, normal_user, admin_user)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Restricted person",
        properties={"secret": "value"},
    )
    db_session.add(entity)
    db_session.flush()
    defined = define_dimension(db_session, project, "clearance", ["sensitive"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["sensitive"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {"secret": requirement},
        )
    db_session.commit()
    source = event(
        db_session,
        project,
        "ontology.object.property_changed",
        asset_kind="entity",
        asset_id=entity.id,
        payload={"old_value": "value"},
    )
    deliver(db_session, normal_user, source)
    assert count_unread(db_session, normal_user.id) == 0
    assert not RecipientAccess(db_session, normal_user.id).allows_row(source)

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "sensitive")
    db_session.commit()
    assert count_unread(db_session, normal_user.id) == 1
    assert RecipientAccess(db_session, normal_user.id).allows_row(source)


def test_notifications_import_without_application_bootstrap():
    import subprocess
    import sys

    subprocess.run([sys.executable, "-c", "import backend.modules.notifications"], check=True)


def test_legacy_row_without_verb_cannot_break_or_bypass_inbox(
    db_session, project, normal_user, admin_user
):
    grant(db_session, project, normal_user, admin_user)
    legacy = deliver(db_session, normal_user, event(db_session, project))
    legacy.verb = None
    db_session.add(legacy)
    db_session.commit()
    valid = deliver(db_session, normal_user, event(db_session, project))
    assert [row.id for row in list_inbox(db_session, normal_user.id)] == [valid.id]
    assert count_unread(db_session, normal_user.id) == 1
    assert mark_read(db_session, normal_user.id, [legacy.id]) == 0


def _inbox(user_client) -> dict[str, dict]:
    body = user_client.get("/api/notifications").json()
    return {row["id"]: row for row in body["notifications"]}


def test_gone_target_stays_readable_without_its_link(
    db_session, project, normal_user, admin_user, user_client
):
    grant(db_session, project, normal_user, admin_user)
    gone = deliver(
        db_session,
        normal_user,
        event(db_session, project, asset_kind="document", asset_id=uuid.uuid4(), payload={"a": 1}),
    )
    row = _inbox(user_client)[str(gone.id)]
    assert row["target_available"] is False
    assert row["payload"] == {"a": 1}
    assert count_unread(db_session, normal_user.id) == 1


def test_hidden_target_withholds_the_whole_notification(
    db_session, project, normal_user, admin_user, user_client
):
    grant(db_session, project, normal_user, admin_user)
    document = _document(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "documents", document.id, "staff")
    db_session.commit()
    hidden = deliver(
        db_session,
        normal_user,
        event(db_session, project, asset_kind="document", asset_id=document.id),
    )
    assert str(hidden.id) not in _inbox(user_client)
    assert count_unread(db_session, normal_user.id) == 0


def test_restricted_then_deleted_target_is_shown_degraded_with_only_its_stored_payload(
    db_session, project, normal_user, admin_user, user_client
):
    grant(db_session, project, normal_user, admin_user)
    document = _document(db_session, project)
    stored = deliver(
        db_session,
        normal_user,
        event(
            db_session,
            project,
            asset_kind="document",
            asset_id=document.id,
            payload={"label": "delivered"},
        ),
    )
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "documents", document.id, "staff")
    db_session.commit()
    assert str(stored.id) not in _inbox(user_client)

    with owner_role(db_session):
        db_session.execute(text("DELETE FROM documents WHERE id = :id"), {"id": document.id})
    db_session.commit()
    row = _inbox(user_client)[str(stored.id)]
    assert row["target_available"] is False
    assert row["payload"] == {"label": "delivered"}
    assert set(row) >= {"verb", "payload", "target_available"}


def test_existence_probe_answers_only_the_callers_own_notifications(
    db_session, project, normal_user, admin_user
):
    gone = event(db_session, project, asset_kind="document", asset_id=uuid.uuid4())
    mine = deliver(db_session, normal_user, gone)
    theirs = deliver(db_session, admin_user, gone)
    result = db_session.scalar(
        text(
            "SELECT pg_get_function_result(p.oid) FROM pg_proc p "
            "WHERE p.proname = 'lodge_notification_targets_exist'"
        )
    )
    assert result == "TABLE(notification_id uuid, target_exists boolean)"

    def probe(user):
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(user.id))),
        ):
            return db_session.execute(
                text(
                    "SELECT notification_id, target_exists "
                    "FROM lodge_notification_targets_exist(CAST(:ids AS uuid[]))"
                ),
                {"ids": [mine.id, theirs.id]},
            ).all()

    assert probe(normal_user) == [(mine.id, False)]
    assert probe(admin_user) == [(theirs.id, False)]
