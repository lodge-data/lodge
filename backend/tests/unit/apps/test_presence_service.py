"""Unit tests for the presence service."""

from __future__ import annotations

import uuid

import fakeredis

from backend.modules.presence.service import (
    _VIEWER_TTL_SECONDS,
    _key,
    heartbeat,
    leave,
    list_viewers,
)


def _fresh_redis():
    return fakeredis.FakeRedis()


class TestHeartbeat:
    def test_adds_viewer_to_hash(self) -> None:
        r = _fresh_redis()
        uid = uuid.uuid4()
        asset_id = uuid.uuid4()
        heartbeat(r, kind="document", asset_id=asset_id, user_id=uid, display_name="Alice")
        viewers = list_viewers(r, kind="document", asset_id=asset_id)
        assert len(viewers) == 1
        assert viewers[0].user_id == uid
        assert viewers[0].display_name == "Alice"

    def test_updates_existing_viewer(self) -> None:
        r = _fresh_redis()
        uid = uuid.uuid4()
        asset_id = uuid.uuid4()
        heartbeat(r, kind="document", asset_id=asset_id, user_id=uid, display_name="Alice")
        heartbeat(r, kind="document", asset_id=asset_id, user_id=uid, display_name="Alice B.")
        viewers = list_viewers(r, kind="document", asset_id=asset_id)
        assert len(viewers) == 1
        assert viewers[0].display_name == "Alice B."

    def test_sets_ttl_on_key(self) -> None:
        r = _fresh_redis()
        uid = uuid.uuid4()
        asset_id = uuid.uuid4()
        heartbeat(r, kind="document", asset_id=asset_id, user_id=uid, display_name="Alice")
        key = _key("document", asset_id)
        ttl = r.ttl(key)
        assert 0 < ttl <= _VIEWER_TTL_SECONDS

    def test_multiple_viewers_on_same_asset(self) -> None:
        r = _fresh_redis()
        asset_id = uuid.uuid4()
        uid1, uid2 = uuid.uuid4(), uuid.uuid4()
        heartbeat(r, kind="entity", asset_id=asset_id, user_id=uid1, display_name="Alice")
        heartbeat(r, kind="entity", asset_id=asset_id, user_id=uid2, display_name="Bob")
        viewers = list_viewers(r, kind="entity", asset_id=asset_id)
        assert len(viewers) == 2
        user_ids = {v.user_id for v in viewers}
        assert uid1 in user_ids
        assert uid2 in user_ids

    def test_different_assets_are_isolated(self) -> None:
        r = _fresh_redis()
        uid = uuid.uuid4()
        asset1 = uuid.uuid4()
        asset2 = uuid.uuid4()
        heartbeat(r, kind="document", asset_id=asset1, user_id=uid, display_name="Alice")
        assert list_viewers(r, kind="document", asset_id=asset2) == []


class TestLeave:
    def test_removes_specific_viewer(self) -> None:
        r = _fresh_redis()
        uid1, uid2 = uuid.uuid4(), uuid.uuid4()
        asset_id = uuid.uuid4()
        heartbeat(r, kind="document", asset_id=asset_id, user_id=uid1, display_name="Alice")
        heartbeat(r, kind="document", asset_id=asset_id, user_id=uid2, display_name="Bob")
        leave(r, kind="document", asset_id=asset_id, user_id=uid1)
        viewers = list_viewers(r, kind="document", asset_id=asset_id)
        assert len(viewers) == 1
        assert viewers[0].user_id == uid2

    def test_idempotent_when_not_present(self) -> None:
        r = _fresh_redis()
        uid = uuid.uuid4()
        asset_id = uuid.uuid4()
        # Should not raise
        leave(r, kind="document", asset_id=asset_id, user_id=uid)


class TestListViewers:
    def test_empty_when_no_viewers(self) -> None:
        r = _fresh_redis()
        result = list_viewers(r, kind="document", asset_id=uuid.uuid4())
        assert result == []

    def test_skips_corrupt_json(self) -> None:
        r = _fresh_redis()
        asset_id = uuid.uuid4()
        key = _key("document", asset_id)
        # Insert a corrupt entry directly.
        r.hset(key, str(uuid.uuid4()), b"not-json")
        # Also insert a valid one.
        uid = uuid.uuid4()
        heartbeat(r, kind="document", asset_id=asset_id, user_id=uid, display_name="Alice")
        viewers = list_viewers(r, kind="document", asset_id=asset_id)
        # Corrupt entry skipped; valid entry returned.
        assert len(viewers) == 1
        assert viewers[0].user_id == uid

    def test_avatar_url_is_stored_and_returned(self) -> None:
        r = _fresh_redis()
        uid = uuid.uuid4()
        asset_id = uuid.uuid4()
        heartbeat(
            r,
            kind="document",
            asset_id=asset_id,
            user_id=uid,
            display_name="Alice",
            avatar_url="https://example.com/avatar.png",
        )
        viewers = list_viewers(r, kind="document", asset_id=asset_id)
        assert viewers[0].avatar_url == "https://example.com/avatar.png"
