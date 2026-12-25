"""Signed playback capabilities for one stored audio or video file.

A media element cannot attach a credential to its requests, and a sandboxed
App Workspace frame has no session cookie to send. A playback token is the
credential instead. There are two purposes, never accepted for each other:

- A viewer playback token (``m2.``) names one project file and carries the
  admitted viewer's binding. Every redemption restores that viewer and rereads
  the file through the governed reader, so a revoked grant refuses the next
  byte range. Playback is viewing and needs read access, not export.
- A staged-object token (``m1.``) names exactly one stored object for a model
  runner. It is minted only for a run's staged inputs, never for a person.

Each is one purpose of the shared signed-capability mechanism, so neither is
accepted as an object-download capability or the reverse.
"""

from __future__ import annotations

import mimetypes
import uuid
from dataclasses import dataclass
from typing import Any

from backend.core.ingestion.categories import classify
from backend.modules.object_storage.download_tokens import (
    make_purpose_token,
    tenant_claim,
    verify_purpose_token,
)
from backend.modules.object_storage.signing import InvalidTokenError

PREFIX = "m1."
_PURPOSE = b"lodge-media-playback-v1"
VIEWER_PREFIX = "m2."
_VIEWER_PURPOSE = b"lodge-media-viewer-playback-v2"

# Viewer tokens are rechecked on every redemption; the lifetime bounds how long
# a copied URL stays usable by its original viewer. Players re-mint before
# expiry and keep their position, so a short lifetime costs one brief rebuffer
# an hour.
MEDIA_TOKEN_TTL_SECONDS = 60 * 60


@dataclass(frozen=True)
class MediaGrant:
    """A model runner's staged object; never minted for a person's playback."""

    key: str
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    content_type: str


def make_media_token(grant: MediaGrant, *, secret: str, expires_in_seconds: int) -> str:
    return make_purpose_token(
        {
            "key": grant.key,
            "tenant_id": str(grant.tenant_id) if grant.tenant_id else None,
            "project_id": str(grant.project_id),
            "content_type": grant.content_type,
        },
        prefix=PREFIX,
        purpose=_PURPOSE,
        secret=secret,
        expires_in_seconds=expires_in_seconds,
    )


def verify_media_token(token: str, *, secret: str) -> MediaGrant:
    claims = verify_purpose_token(token, prefix=PREFIX, purpose=_PURPOSE, secret=secret)
    try:
        content_type = claims["content_type"]
        if not isinstance(content_type, str) or not is_playable_media_type(content_type):
            raise ValueError("media type")
        return MediaGrant(
            key=claims["key"],
            tenant_id=tenant_claim(claims["tenant_id"]),
            project_id=uuid.UUID(claims["project_id"]),
            content_type=content_type,
        )
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidTokenError("Invalid media token scope") from exc


@dataclass(frozen=True)
class ViewerMediaGrant:
    """One project file for one admitted viewer; redeemed only after a recheck."""

    file_id: uuid.UUID
    key: str
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    binding: dict[str, Any]


def make_viewer_media_token(
    grant: ViewerMediaGrant, *, secret: str, expires_in_seconds: int
) -> str:
    return make_purpose_token(
        {
            "file_id": str(grant.file_id),
            "key": grant.key,
            "tenant_id": str(grant.tenant_id) if grant.tenant_id else None,
            "project_id": str(grant.project_id),
            "binding": grant.binding,
        },
        prefix=VIEWER_PREFIX,
        purpose=_VIEWER_PURPOSE,
        secret=secret,
        expires_in_seconds=expires_in_seconds,
    )


def verify_viewer_media_token(token: str, *, secret: str) -> ViewerMediaGrant:
    claims = verify_purpose_token(
        token, prefix=VIEWER_PREFIX, purpose=_VIEWER_PURPOSE, secret=secret
    )
    try:
        binding = claims["binding"]
        if not isinstance(binding, dict):
            raise TypeError("binding")
        return ViewerMediaGrant(
            file_id=uuid.UUID(claims["file_id"]),
            key=claims["key"],
            tenant_id=tenant_claim(claims["tenant_id"]),
            project_id=uuid.UUID(claims["project_id"]),
            binding=binding,
        )
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidTokenError("Invalid viewer media token scope") from exc


def is_playable_media_type(content_type: str) -> bool:
    """Whether bytes may be served for playback under this type.

    Only audio and video: a playback URL must never serve a document or a
    page a browser would render as active content.
    """
    major, _, minor = content_type.partition("/")
    return (
        major in {"audio", "video"}
        and bool(minor)
        and all(char.isalnum() or char in "-+." for char in minor)
    )


def playable_media_type(content_type: str | None, filename: str) -> str | None:
    """The audio/video type to serve a stored file as, or None when it is not media.

    Whether a file is media is the ingest classifier's decision (MIME first,
    then extension), so playback and ingest never disagree. Uploads often
    arrive as ``application/octet-stream``; the served type then comes from
    the file name.
    """
    if classify(content_type, filename) not in ("audio", "video"):
        return None
    for candidate in (content_type, mimetypes.guess_type(filename)[0]):
        if candidate and is_playable_media_type(candidate):
            return candidate
    return None


__all__ = [
    "MEDIA_TOKEN_TTL_SECONDS",
    "PREFIX",
    "VIEWER_PREFIX",
    "MediaGrant",
    "ViewerMediaGrant",
    "is_playable_media_type",
    "make_media_token",
    "make_viewer_media_token",
    "playable_media_type",
    "verify_media_token",
    "verify_viewer_media_token",
]
