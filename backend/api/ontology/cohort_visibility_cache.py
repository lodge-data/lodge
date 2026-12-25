"""Reuse caller-invariant projection visibility under the read-cache fence."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from zlib import decompressobj
from zlib import error as ZlibError

from backend.api.ontology.read_cache import ReadCacheLookup
from backend.core.middleware.principal_context import get_access_principal
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.entity_visibility_models import EntityPageRow
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.read_cache.fence import capability_class
from backend.modules.ontology.read_cache.identity import request_identity, response_etag

_MAX_ENTRIES = 100_000
_MAX_BODY_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class _Scope:
    identity: str
    fence: str


_scope: ContextVar[_Scope | None] = ContextVar("cohort_visibility_cache", default=None)


@contextmanager
def visibility_cache_scope(
    lookup: ReadCacheLookup,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    capabilities: frozenset[str],
    cohort: Any,
) -> Iterator[None]:
    """Enable reuse only after the response cache proves caller invariance."""
    scope = None
    principal = get_access_principal()
    if lookup.cacheable and lookup.fence and principal is not None:
        scope = _Scope(
            identity=request_identity(
                surface="ontology.cohort_projection_visibility",
                project_id=project_id,
                tenant_id=tenant_id,
                branch_id=current_project_branch_id(),
                capability_class=capability_class(capabilities),
                spec={
                    "principal_kind": principal.kind,
                    "entity_type": cohort.entity_type,
                    "property_filters": sorted(cohort.prop),
                },
            ),
            fence=lookup.fence,
        )
    token = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(token)


def _decode(
    entry: store.CachedResponse | None, requested_keys: Sequence[str]
) -> dict[str, list[Any] | None]:
    if entry is None:
        return {}
    try:
        decompressor = decompressobj(wbits=31)
        body = decompressor.decompress(entry.gzip_body, _MAX_BODY_BYTES + 1)
        if len(body) > _MAX_BODY_BYTES or not decompressor.eof or decompressor.unused_data:
            return {}
        raw = json.loads(body)
        if not isinstance(raw, dict) or len(raw) > _MAX_ENTRIES:
            return {}
        # Only requested keys can be returned. They are canonical UUID strings
        # produced by this request; validate their values before trusting them.
        # Unrequested entries are checked when a later read asks for them.
        for key in requested_keys:
            if key not in raw:
                continue
            value = raw[key]
            if value is not None and (
                not isinstance(value, list)
                or len(value) != 3
                or not isinstance(value[0], str)
                or not isinstance(value[1], str)
                or type(value[2]) is not int
            ):
                return {}
        return raw
    except (ValueError, TypeError, AttributeError, ZlibError):
        return {}


def _encode_bounded(value: dict[str, list[Any] | None]) -> bytes | None:
    body = bytearray()
    for chunk in json.JSONEncoder(separators=(",", ":")).iterencode(value):
        encoded = chunk.encode()
        if len(body) + len(encoded) > _MAX_BODY_BYTES:
            return None
        body.extend(encoded)
    return bytes(body)


def projection_visibility(
    entity_ids: Sequence[uuid.UUID],
    *,
    operation: str,
    fetch: Callable[[list[uuid.UUID]], list[EntityPageRow]],
) -> list[EntityPageRow]:
    """Fetch missing decisions; cached entries are fenced and never truncate reads."""
    scope = _scope.get()
    if scope is None or len(entity_ids) > _MAX_ENTRIES:
        return fetch(list(entity_ids))
    # Aggregate and read operations may apply different record rules.
    identity = hashlib.sha256(f"{scope.identity}:{operation}".encode()).hexdigest()
    requested = [(entity_id, str(entity_id)) for entity_id in entity_ids]
    known = _decode(store.read_entry(identity, scope.fence), [key for _, key in requested])
    missing = [(entity_id, key) for entity_id, key in requested if key not in known]
    if missing:
        fetched = fetch([entity_id for entity_id, _ in missing])
        found = {row.entity_id: row for row in fetched}
        for entity_id, key in missing:
            row = found.get(entity_id)
            known[key] = (
                [row.entity_type, row.canonical_name, row.mention_count] if row else None
            )
        if len(known) <= _MAX_ENTRIES:
            body = _encode_bounded(known)
            if body is not None:
                store.write_entry(
                    identity=identity,
                    fence=scope.fence,
                    etag=response_etag(identity, scope.fence),
                    details={"surface": "ontology.cohort_projection_visibility"},
                    gzip_body=store.compress(body),
                    recent=False,
                )
    result = []
    for entity_id, key in requested:
        values = known[key]
        if values is not None:
            result.append(
                EntityPageRow(
                    entity_id=entity_id,
                    sort_value=None,
                    entity_type=values[0],
                    canonical_name=values[1],
                    mention_count=values[2],
                )
            )
    return result
