"""Projection visibility reuse never outlives the response cache's access fence."""

import json
import uuid
from types import SimpleNamespace

import pytest

from backend.api.ontology import cohort_visibility_cache as cache
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.entity_visibility_models import EntityPageRow
from backend.modules.ontology.read_cache import store


@pytest.fixture
def memory_cache(monkeypatch):
    entries = {}

    def read(identity, fence):
        entry = entries.get(identity)
        return entry[1] if entry and entry[0] == fence else None

    def write(*, identity, fence, etag, details, gzip_body, **_kwargs):
        entries[identity] = (fence, store.CachedResponse(etag, details, gzip_body))
        return True

    monkeypatch.setattr(store, "read_entry", read)
    monkeypatch.setattr(store, "write_entry", write)
    return entries


def _row(entity_id):
    return EntityPageRow(entity_id, None, "person", f"name-{entity_id}", 2)


def _scope(
    *,
    cacheable=True,
    fence="v1",
    project_id=None,
    tenant_id=None,
    capabilities=frozenset(),
    prop=None,
):
    return cache.visibility_cache_scope(
        ReadCacheLookup(surface="cohort", cacheable=cacheable, fence=fence),
        project_id=project_id or uuid.UUID(int=1),
        tenant_id=tenant_id,
        capabilities=capabilities,
        cohort=SimpleNamespace(entity_type="person", prop=prop or []),
    )


def test_only_missing_ids_are_governed_again_and_denials_remain_denied(memory_cache):
    first, denied, added = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    calls = []

    def fetch(ids):
        calls.append(ids)
        return [_row(entity_id) for entity_id in ids if entity_id != denied]

    with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))), _scope():
        assert cache.projection_visibility([first, denied], operation="aggregate", fetch=fetch) == [
            _row(first)
        ]
        assert cache.projection_visibility(
            [first, denied, added], operation="aggregate", fetch=fetch
        ) == [_row(first), _row(added)]
        assert calls == [[first, denied], [added]]


@pytest.mark.parametrize(
    "change", ["fence", "project", "tenant", "kind", "capabilities", "filters", "operation"]
)
def test_scope_changes_do_not_reuse_visibility(memory_cache, change):
    entity_id = uuid.uuid4()
    calls = []

    def fetch(ids):
        calls.append(ids)
        return [_row(item) for item in ids]

    principal = AccessPrincipal("user", str(uuid.uuid4()))
    with principal_scope(principal), _scope():
        assert cache.projection_visibility([entity_id], operation="aggregate", fetch=fetch)
    alternate = {
        "fence": {"fence": "v2"},
        "project": {"project_id": uuid.uuid4()},
        "tenant": {"tenant_id": uuid.uuid4()},
        "capabilities": {"capabilities": frozenset({"ontology.restricted.read"})},
        "filters": {"prop": ["status=active"]},
    }.get(change, {})
    new_principal = (
        AccessPrincipal("public_app", "public-app:test") if change == "kind" else principal
    )
    operation = "read" if change == "operation" else "aggregate"
    with principal_scope(new_principal), _scope(**alternate):
        assert cache.projection_visibility([entity_id], operation=operation, fetch=fetch)
    assert calls == [[entity_id], [entity_id]]


def test_dependent_and_system_reads_never_use_the_shared_cache(memory_cache):
    entity_id = uuid.uuid4()
    calls = []

    def fetch(ids):
        calls.append(ids)
        return [_row(item) for item in ids]

    for principal, cacheable in [(AccessPrincipal("user", str(uuid.uuid4())), False), (None, True)]:
        with principal_scope(principal), _scope(cacheable=cacheable):
            cache.projection_visibility([entity_id], operation="aggregate", fetch=fetch)
            cache.projection_visibility([entity_id], operation="aggregate", fetch=fetch)
    assert calls == [[entity_id]] * 4
    assert memory_cache == {}


def test_corrupt_cache_and_large_request_fall_back_to_complete_read(memory_cache, monkeypatch):
    ids = [uuid.uuid4(), uuid.uuid4()]
    calls = []

    def fetch(items):
        calls.append(items)
        return [_row(item) for item in items]

    with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))), _scope():
        cache.projection_visibility(ids, operation="aggregate", fetch=fetch)
        key = next(iter(memory_cache))
        fence, entry = memory_cache[key]
        memory_cache[key] = (fence, store.CachedResponse(entry.etag, {}, b"invalid gzip"))
        assert cache.projection_visibility(ids, operation="aggregate", fetch=fetch) == [
            _row(i) for i in ids
        ]
        monkeypatch.setattr(cache, "_MAX_ENTRIES", 1)
        assert cache.projection_visibility(ids, operation="aggregate", fetch=fetch) == [
            _row(i) for i in ids
        ]
    assert calls == [ids, ids, ids]


@pytest.mark.parametrize("invalid", [["person", "name", True], ["person"], "bad"])
def test_only_requested_entries_are_validated_and_invalid_decisions_are_refetched(
    memory_cache, invalid
):
    visible, corrupt = uuid.uuid4(), uuid.uuid4()
    calls = []

    def fetch(items):
        calls.append(items)
        return [_row(item) for item in items if item != corrupt]

    with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))), _scope():
        assert cache.projection_visibility([visible, corrupt], operation="read", fetch=fetch) == [
            _row(visible)
        ]
        key = next(iter(memory_cache))
        fence, entry = memory_cache[key]
        cached = json.loads(entry.body())
        cached[str(corrupt)] = invalid
        memory_cache[key] = (
            fence,
            store.CachedResponse(entry.etag, {}, store.compress(json.dumps(cached).encode())),
        )

        # A malformed unrelated entry cannot deny a valid cached decision.
        assert cache.projection_visibility([visible], operation="read", fetch=fetch) == [
            _row(visible)
        ]
        assert calls == [[visible, corrupt]]
        # The malformed decision itself is never trusted: it is governed again.
        assert cache.projection_visibility([corrupt], operation="read", fetch=fetch) == []
        assert calls == [[visible, corrupt], [corrupt]]


def test_branch_scope_is_part_of_visibility_identity(memory_cache):
    entity_id = uuid.uuid4()
    calls = []

    def fetch(ids):
        calls.append(ids)
        return [_row(item) for item in ids]

    with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))):
        with _scope():
            cache.projection_visibility([entity_id], operation="aggregate", fetch=fetch)
        with selected_branch_scope(uuid.uuid4()), _scope():
            cache.projection_visibility([entity_id], operation="aggregate", fetch=fetch)
    assert calls == [[entity_id], [entity_id]]


def test_oversized_cached_payload_is_a_miss_and_does_not_truncate(memory_cache, monkeypatch):
    ids = [uuid.uuid4(), uuid.uuid4()]
    calls = []

    def fetch(items):
        calls.append(items)
        return [_row(item) for item in items]

    with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))), _scope():
        assert cache.projection_visibility(ids, operation="aggregate", fetch=fetch) == [
            _row(item) for item in ids
        ]
        monkeypatch.setattr(cache, "_MAX_BODY_BYTES", 64)
        assert cache.projection_visibility(ids, operation="aggregate", fetch=fetch) == [
            _row(item) for item in ids
        ]
    assert calls == [ids, ids]
