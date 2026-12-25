from __future__ import annotations

import time
import uuid

import pytest

from backend.modules.object_storage.download_tokens import (
    make_resource_download_token,
    verify_resource_download_token,
)
from backend.modules.object_storage.media_tokens import (
    PREFIX,
    MediaGrant,
    is_playable_media_type,
    make_media_token,
    playable_media_type,
    verify_media_token,
)
from backend.modules.object_storage.signing import InvalidTokenError, make_download_token

SECRET = "media-test-secret"
GRANT = MediaGrant(
    key="files/game.mp4",
    tenant_id=uuid.uuid4(),
    project_id=uuid.uuid4(),
    content_type="video/mp4",
)


def test_round_trip_preserves_the_whole_grant() -> None:
    token = make_media_token(GRANT, secret=SECRET, expires_in_seconds=60)

    assert verify_media_token(token, secret=SECRET) == GRANT


def test_other_secret_is_refused() -> None:
    token = make_media_token(GRANT, secret=SECRET, expires_in_seconds=60)

    with pytest.raises(InvalidTokenError):
        verify_media_token(token, secret="other")


def test_expired_token_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    token = make_media_token(GRANT, secret=SECRET, expires_in_seconds=1)
    monkeypatch.setattr(time, "time", lambda: 10**12)

    with pytest.raises(InvalidTokenError):
        verify_media_token(token, secret=SECRET)


def test_media_and_download_capabilities_are_not_interchangeable() -> None:
    media = make_media_token(GRANT, secret=SECRET, expires_in_seconds=60)
    download = make_resource_download_token(
        GRANT.key, tenant_id=GRANT.tenant_id, secret=SECRET, expires_in_seconds=60
    )

    with pytest.raises(InvalidTokenError):
        verify_resource_download_token(media, secret=SECRET)
    with pytest.raises(InvalidTokenError):
        verify_media_token(download, secret=SECRET)
    # A download-shaped payload re-prefixed as media fails the derived key.
    with pytest.raises(InvalidTokenError):
        verify_media_token(PREFIX + download.removeprefix("v2."), secret=SECRET)


def test_a_grant_for_a_non_media_type_is_refused_on_redeem() -> None:
    import hashlib
    import hmac
    import json

    key = hmac.new(SECRET.encode(), b"lodge-media-playback-v1", hashlib.sha256).hexdigest()
    payload = json.dumps(
        {
            "key": "files/page.html",
            "tenant_id": None,
            "project_id": str(uuid.uuid4()),
            "content_type": "text/html",
        }
    )
    forged = PREFIX + make_download_token(payload, secret=key, expires_in_seconds=60)

    with pytest.raises(InvalidTokenError):
        verify_media_token(forged, secret=SECRET)


@pytest.mark.parametrize(
    ("content_type", "playable"),
    [
        ("video/mp4", True),
        ("audio/mpeg", True),
        ("video/x-matroska", True),
        ("video/", False),
        ("text/html", False),
        ("application/octet-stream", False),
        ("video/mp4; codecs=avc1", False),
        ("image/svg+xml", False),
    ],
)
def test_playable_media_types(content_type: str, playable: bool) -> None:
    assert is_playable_media_type(content_type) is playable


@pytest.mark.parametrize(
    ("content_type", "filename", "served"),
    [
        ("video/mp4", "game.mp4", "video/mp4"),
        ("application/octet-stream", "game.mp4", "video/mp4"),
        (None, "call.mp3", "audio/mpeg"),
        ("application/octet-stream", "notes.html", None),
        ("text/html", "page.mp4", None),
        ("image/png", "frame.png", None),
    ],
)
def test_playback_type_follows_the_ingest_classifier(
    content_type: str | None, filename: str, served: str | None
) -> None:
    assert playable_media_type(content_type, filename) == served
