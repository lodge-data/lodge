"""The unread badge pays for the unread set, not for the inbox's history.

Every open tab polls ``GET /notifications/unread-count``. It used to resolve
authority for every distinct scope the recipient had ever been notified about,
read or not, then count through a VALUES list of all of them, and it read
markings and asset ownership once per (project, kind): measured 1.6 s and 444
statements on a 40-project inbox. Source admission is now one batched
statement per project, and asset ownership one read per kind.
Authority is still resolved at every read
(``test_notification_authority_contract.py``); these tests pin what it costs.
"""

import uuid
from datetime import timedelta

import pytest

from backend.models.base import utcnow
from backend.models.communications.notifications import Notification
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.notifications import access, count_unread

pytestmark = pytest.mark.contract


def _project(session, like, owner, name):
    row = Project(id=uuid.uuid4(), tenant_id=like.tenant_id, name=name, owner_id=owner.id)
    session.add(row)
    session.flush()
    return row


def _entity(session, project, name):
    row = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="country",
        canonical_name=name,
    )
    session.add(row)
    session.flush()
    return row


def _notify(session, user, project, *, read, asset=None, verb="comment.mentioned"):
    delivered = utcnow()
    session.add(
        Notification(
            tenant_id=project.tenant_id,
            event_id=uuid.uuid4(),
            user_id=user.id,
            delivery="in_app",
            project_id=project.id,
            asset_kind="entity" if asset is not None else None,
            asset_id=asset.id if asset is not None else None,
            verb=verb if asset is not None else "project.updated",
            payload={},
            delivered_at=delivered,
            read_at=delivered + timedelta(minutes=1) if read else None,
        )
    )


def test_read_history_costs_the_badge_nothing(db_session, project, admin_user, monkeypatch):
    unread_entity = _entity(db_session, project, "Unread")
    for _ in range(3):
        _notify(db_session, admin_user, project, read=False, asset=unread_entity)
    history = [_project(db_session, project, admin_user, f"History {i}") for i in range(12)]
    for old in history:
        old_entity = _entity(db_session, old, "Seen")
        for _ in range(5):
            _notify(db_session, admin_user, old, read=True, asset=old_entity)
    db_session.commit()

    authorized: list[uuid.UUID] = []
    original = access.RecipientAccess._project_authority

    def _spy(self, project_id):
        authorized.append(project_id)
        return original(self, project_id)

    monkeypatch.setattr(access.RecipientAccess, "_project_authority", _spy)

    assert count_unread(db_session, admin_user.id) == 3
    assert set(authorized) == {project.id}


def test_source_admission_is_batched_per_project_and_ownership_per_kind(
    db_session, project, admin_user, monkeypatch
):
    projects = [
        project,
        *(_project(db_session, project, admin_user, f"Inbox {i}") for i in range(4)),
    ]
    for inbox_project in projects:
        _notify(
            db_session,
            admin_user,
            inbox_project,
            read=False,
            asset=_entity(db_session, inbox_project, "Named"),
        )
    db_session.commit()

    calls = {"admitted": 0, "owners": 0}
    admitted = access.visible_notification_assets
    owners = access.RecipientAccess._asset_projects

    def _admitted(*args, **kwargs):
        calls["admitted"] += 1
        return admitted(*args, **kwargs)

    def _owners(self, kind, ids):
        calls["owners"] += 1
        return owners(self, kind, ids)

    monkeypatch.setattr(access, "visible_notification_assets", _admitted)
    monkeypatch.setattr(access.RecipientAccess, "_asset_projects", _owners)

    assert count_unread(db_session, admin_user.id) == len(projects)
    assert calls == {"admitted": len(projects), "owners": 1}


def test_an_asset_moved_to_another_project_is_not_counted(db_session, project, admin_user):
    elsewhere = _project(db_session, project, admin_user, "Elsewhere")
    moved = _entity(db_session, project, "Moved")
    _notify(db_session, admin_user, project, read=False, asset=moved)
    db_session.commit()
    assert count_unread(db_session, admin_user.id) == 1

    moved.project_id = elsewhere.id
    db_session.add(moved)
    db_session.commit()
    assert count_unread(db_session, admin_user.id) == 0
