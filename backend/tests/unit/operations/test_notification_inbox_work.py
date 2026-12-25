"""Inbox work is proportional to the requested page or mutation candidates."""

import uuid
from datetime import timedelta

import pytest

from backend.models.base import utcnow
from backend.models.communications.notifications import Notification
from backend.modules.notifications import count_unread, list_inbox, mark_all_read, mark_read
from backend.modules.notifications.access import RecipientAccess

pytestmark = pytest.mark.unit


def seed(
    session, user, *, count, read=False, verb="saved_search.alert", stamp=None, channel="in_app"
):
    rows = [
        Notification(
            user_id=user.id,
            tenant_id=user.tenant_id,
            event_id=uuid.uuid4(),
            delivery=channel,
            verb=verb,
            asset_kind="document",
            asset_id=uuid.uuid4(),
            delivered_at=stamp or utcnow(),
            read_at=utcnow() if read else None,
            payload={},
        )
        for _ in range(count)
    ]
    session.add_all(rows)
    session.flush()
    return rows


@pytest.fixture
def prepared(monkeypatch):
    batches = []
    original = RecipientAccess.prepare

    def observe(self, scopes):
        scopes = list(scopes)
        batches.append(scopes)
        return original(self, scopes)

    monkeypatch.setattr(RecipientAccess, "prepare", observe)
    return batches


def test_page_and_writes_do_not_authorize_read_history(db_session, normal_user, prepared):
    old = utcnow() - timedelta(days=1)
    seed(db_session, normal_user, count=1000, read=True, stamp=old)
    unread = seed(db_session, normal_user, count=3)
    seed(db_session, normal_user, count=7, channel="email")

    assert len(list_inbox(db_session, normal_user.id, limit=20)) == 20
    assert sum(map(len, prepared)) == 50
    prepared.clear()
    assert count_unread(db_session, normal_user.id) == 3
    assert sum(map(len, prepared)) == 3
    prepared.clear()
    assert mark_read(db_session, normal_user.id, [unread[0].id]) == 1
    assert sum(map(len, prepared)) == 1
    prepared.clear()
    assert mark_all_read(db_session, normal_user.id) == 2
    assert sum(map(len, prepared)) == 2
    prepared.clear()
    assert count_unread(db_session, normal_user.id) == 0
    assert prepared == []


def test_denied_batches_and_timestamp_ties_do_not_hide_visible_rows(db_session, normal_user):
    stamp = utcnow()
    visible = seed(db_session, normal_user, count=3, stamp=stamp - timedelta(days=1))
    # More than one full denied batch must not end the authorized page scan.
    seed(db_session, normal_user, count=105, stamp=stamp, verb="private.unknown")
    expected = sorted((row.id for row in visible), reverse=True)
    assert [row.id for row in list_inbox(db_session, normal_user.id, limit=3)] == expected
    assert count_unread(db_session, normal_user.id) == 3
    assert mark_all_read(db_session, normal_user.id) == 3
    assert list_inbox(db_session, normal_user.id, unread_only=True) == []


def test_mark_all_only_authorizes_snapshot_candidates(db_session, normal_user, prepared):
    stamp = utcnow()
    older = seed(db_session, normal_user, count=1, stamp=stamp - timedelta(days=1))[0]
    newer = seed(db_session, normal_user, count=1, stamp=stamp + timedelta(days=1))[0]
    assert mark_all_read(db_session, normal_user.id, before=stamp) == 1
    assert sum(map(len, prepared)) == 1
    db_session.expire_all()
    assert db_session.get(Notification, older.id).read_at is not None
    assert db_session.get(Notification, newer.id).read_at is None
