"""Projection render reuse is bounded and scoped to the existing read fence."""

import gzip
import json
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Request

from backend.api.ontology import cohort_render_cache as cache
from backend.api.ontology.entity_batch_models import SnapshotBatchRequest
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.read_cache.store import CachedResponse


def _body():
    return SnapshotBatchRequest.model_validate(
        {
            "cohort": {"entity_type": "person", "view": "summary"},
            "as_of": "2025-12-31T00:00:00Z",
            "include_snapshot": False,
            "property_names": ["score"],
            "history_summary": {
                "start": "2025-01-01T00:00:00Z",
                "end": "2025-12-31T00:00:00Z",
                "anchor_property": "score",
                "projection": {"measures": ["entity_count"]},
            },
        }
    )


def test_key_ignores_as_of_and_keeps_access_scope():
    project, tenant = uuid.uuid4(), uuid.uuid4()
    request = Request({"type": "http", "query_string": b""})
    lookup = ReadCacheLookup(surface="cohort", cacheable=True, fence="revision")
    body = _body()

    def key(
        value=body, *, current_project=project, current_tenant=tenant, capabilities=frozenset()
    ):
        return cache.render_key(
            lookup,
            request,
            value,
            project_id=current_project,
            tenant_id=current_tenant,
            capabilities=capabilities,
        )

    with principal_scope(AccessPrincipal("user", "reader")):
        original = key()
        assert original is not None
        assert key(body.model_copy(update={"as_of": body.as_of - timedelta(days=1)})) == original
        assert key(body.model_copy(update={"property_names": ["other"]})) != original
        assert key(current_project=uuid.uuid4()) != original
        assert key(current_tenant=uuid.uuid4()) != original
        assert key(capabilities=frozenset({"ontology.data.read"})) != original
        with selected_branch_scope(uuid.uuid4()):
            assert key() != original
        assert key(body.model_copy(update={"include_history": True})) is None
        row_summary = body.history_summary.model_copy(update={"projection": None})
        assert key(body.model_copy(update={"history_summary": row_summary})) is None
        assert (
            cache.render_key(
                ReadCacheLookup(surface="cohort"),
                request,
                body,
                project_id=project,
                tenant_id=tenant,
                capabilities=frozenset(),
            )
            is None
        )
        with principal_scope(AccessPrincipal("service_account", "reader")):
            assert key() != original
    with principal_scope(None):
        assert key() is None


def test_projection_key_shares_property_order_only_for_snapshot_free_reads():
    from backend.api.ontology.entity_cohort_cache import cohort_spec

    project, tenant = uuid.uuid4(), uuid.uuid4()
    request = Request({"type": "http", "query_string": b""})
    lookup = ReadCacheLookup(surface="cohort", cacheable=True, fence="revision")
    body = _body().model_copy(update={"property_names": ["score", "position"]})
    reordered = body.model_copy(update={"property_names": ["position", "score"]})

    def key(value):
        return cache.render_key(
            lookup, request, value, project_id=project, tenant_id=tenant, capabilities=frozenset()
        )

    with principal_scope(AccessPrincipal("user", "reader")):
        assert key(body) == key(reordered)
        assert key(body) != key(body.model_copy(update={"property_names": ["score"]}))
        assert key(body) != key(
            body.model_copy(update={"property_names": ["score", "position", "position"]})
        )
        assert key(body.model_copy(update={"include_snapshot": True})) != key(
            reordered.model_copy(update={"include_snapshot": True})
        )
        summary = body.history_summary
        assert summary is not None
        assert key(
            body.model_copy(
                update={
                    "history_summary": summary.model_copy(
                        update={"group_by": ["score", "position"]}
                    )
                }
            )
        ) != key(
            body.model_copy(
                update={
                    "history_summary": summary.model_copy(
                        update={"group_by": ["position", "score"]}
                    )
                }
            )
        )

    # Ordinary cohort responses can have property-ordered columns.
    assert cohort_spec(request, body) != cohort_spec(request, reordered)


def test_corrupt_or_oversized_entry_is_a_miss(monkeypatch):
    key = cache.RenderKey("id", "revision")
    now = datetime.now(UTC)
    monkeypatch.setattr(cache, "_MAX_BODY_BYTES", 32)
    for compressed in (b"bad gzip", gzip.compress(b"x" * 33), gzip.compress(b"{}") + b"trailing"):
        monkeypatch.setattr(
            cache.store, "read_entry", lambda *_a, body=compressed: CachedResponse("", {}, body)
        )
        assert cache.read_render(key, now) is None


def test_only_a_fresh_complete_projection_is_reused(monkeypatch):
    key = cache.RenderKey("id", "revision")
    result = {
        "as_of": "2025-01-01T00:00:00Z",
        "summary_projection": {"fresh": True, "revision": "r1"},
        "summary_index": {"measures": {"entity_count": 1}},
        "effective_limit": 1,
    }

    def entry():
        return CachedResponse("", {}, gzip.compress(json.dumps(result).encode()))

    monkeypatch.setattr(cache.store, "read_entry", lambda *_a: entry())
    when = datetime(2025, 3, 1, tzinfo=UTC)
    assert cache.read_render(key, when) == {**result, "as_of": when}
    result["summary_projection"]["fresh"] = False
    assert cache.read_render(key, when) is None
    result["summary_projection"]["fresh"] = True
    del result["summary_index"]
    assert cache.read_render(key, when) is None
