"""The identity of a cached read, and the validator derived from it.

The identity names everything a response can depend on that is not stored data:
which version of the response format it was built under, the project, tenant and
branch it was read in, the caller's policy-capability class, and the normalized
request. Stored data enters
through the fence (``fence.py``), never through the identity.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from backend.modules.ontology.read_cache.format_version import READ_CACHE_FORMAT_VERSION


def request_identity(
    *,
    surface: str,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    capability_class: tuple[str, ...],
    spec: dict[str, Any],
) -> str:
    """A stable digest of the request in every dimension that is not data.

    ``spec`` is already normalized by the caller (sorted filters, defaults
    applied); dictionaries are serialized with sorted keys, lists keep their
    order because order is meaningful for fields and columns.
    """

    canonical = json.dumps(
        {
            # Not the deployed build: a deploy that leaves response-shaping code
            # alone must keep the cache. ``format_contract`` fails the build when
            # that code changes without the version or the record moving.
            "format": READ_CACHE_FORMAT_VERSION,
            "surface": surface,
            "project": str(project_id),
            "tenant": str(tenant_id) if tenant_id is not None else None,
            "branch": str(branch_id) if branch_id is not None else None,
            "class": list(capability_class),
            "spec": spec,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def response_etag(identity: str, fence: str) -> str:
    """A strong validator: the identity and the version the bytes were computed at."""

    return '"' + hashlib.sha256(f"{identity}:{fence}".encode()).hexdigest()[:32] + '"'


def gzip_etag(etag: str) -> str:
    """The validator of the gzip representation of the response ``etag`` names.

    A strong validator names one sequence of bytes, and the gzip form is another
    sequence than the identity form, so it gets its own value.
    """

    return etag[:-1] + '-gz"'


def _resource_version(etag: str) -> str:
    """An ``ETag`` without weakness or content-coding: the version of the content."""

    bare = etag.strip().removeprefix("W/")
    return bare[:-4] + '"' if bare.endswith('-gz"') else bare


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """RFC 9110 weak comparison of an ``If-None-Match`` list against ``etag``.

    Weak comparison is the rule for ``If-None-Match``; here it also ignores the
    content-coding suffix, since both representations carry one content version.
    """

    if not if_none_match:
        return False
    candidates = [part.strip() for part in if_none_match.split(",")]
    if "*" in candidates:
        return True
    return any(_resource_version(candidate) == _resource_version(etag) for candidate in candidates)


__all__ = ["etag_matches", "gzip_etag", "request_identity", "response_etag"]
