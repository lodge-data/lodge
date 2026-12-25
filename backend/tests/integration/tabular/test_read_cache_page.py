"""Stored responses for ``GET /entities/page``: what is served, to whom, and until when."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.api.ontology import entity_query
from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.read_cache import fence, store
from backend.modules.ontology.read_cache.identity import gzip_etag
from backend.modules.permissions import add_member
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players
from backend.tests.conftest import _token_for
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PARAMS: dict[str, Any] = {
    "entity_type": "player",
    "fields": ["rating", "position"],
    "order_by": "rating:desc",
    "limit": 100,
}


@pytest.fixture
def computations(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """One entry per time the page route computed its rows rather than served bytes."""

    calls: list[str] = []
    original = EntityVisibility.page

    def counted(self: EntityVisibility, **kwargs: Any):
        calls.append("page")
        return original(self, **kwargs)

    monkeypatch.setattr(EntityVisibility, "page", counted)
    return calls


def _seed(db_session: Session, project: Project) -> dict[str, Entity]:
    """Players committed by an earlier transaction, as a reader finds committed data."""
    players = _seed_players(db_session, project)
    commit_boundary(db_session)
    return players


def _get(client: TestClient, project: Project, *, as_user: User | None = None, **overrides: Any):
    """One page read; ``as_user`` reads as that user on the same client.

    The fixtures share one client, and a second client would run the application
    on a second event loop, so the credential travels with the request instead.
    """
    params = {"project_id": str(project.id), **PARAMS, **overrides}
    headers = {"Authorization": f"Bearer {_token_for(as_user)}"} if as_user else {}
    return client.get("/api/ontology/entities/page", params=params, headers=headers)


def _names(response) -> list[str]:
    return [row["canonical_name"] for row in response.json()["items"]]


def test_a_repeated_read_is_served_from_stored_bytes_identical_to_the_first(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)

    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert first.status_code == second.status_code == 200
    assert computations == ["page"]
    assert second.content == first.content
    assert second.headers["etag"] == gzip_etag(first.headers["etag"])
    assert first.headers["cache-control"] == "private, no-cache"
    assert first.headers["content-type"] == "application/json"


def test_stored_bytes_are_the_bytes_the_route_returns_without_the_cache(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    cached = _get(admin_client, project)
    monkeypatch.setattr(settings, "read_cache_enabled", False)

    uncached = _get(admin_client, project)

    assert "etag" not in uncached.headers
    assert cached.content == uncached.content


def test_different_requests_do_not_share_an_entry(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)

    by_rating = _get(admin_client, project)
    by_name = _get(admin_client, project, order_by="name")
    fewer = _get(admin_client, project, limit=2)

    assert computations == ["page", "page", "page"]
    assert len({by_rating.headers["etag"], by_name.headers["etag"], fewer.headers["etag"]}) == 3
    assert len(_names(fewer)) == 2


def test_property_filters_are_one_request_in_any_order(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)

    one = _get(admin_client, project, prop=["position:eq:G", "rating:gt:0.4"])
    other = _get(admin_client, project, prop=["rating:gt:0.4", "position:eq:G"])

    assert computations == ["page"]
    assert one.content == other.content


def test_if_none_match_answers_304_without_a_body(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)
    first = _get(admin_client, project)

    revalidated = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), **PARAMS},
        headers={"If-None-Match": first.headers["etag"]},
    )
    stale = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), **PARAMS},
        headers={"If-None-Match": '"not-the-validator"'},
    )

    assert revalidated.status_code == 304
    assert revalidated.content == b""
    assert revalidated.headers["etag"] == first.headers["etag"]
    assert stale.status_code == 200
    assert computations == ["page"]


def test_a_matching_validator_is_a_304_even_after_its_entry_is_evicted(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    read_cache_redis,
) -> None:
    _seed(db_session, project)
    first = _get(admin_client, project)
    read_cache_redis.flushall()

    revalidated = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), **PARAMS},
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert revalidated.status_code == 304
    assert revalidated.headers["etag"] == first.headers["etag"]
    assert computations == ["page"]


def test_a_write_makes_the_stored_bytes_unservable(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    players = _seed(db_session, project)
    before = _get(admin_client, project)

    players["Ada"].properties = {**players["Ada"].properties, "rating": 0.1}
    db_session.add(players["Ada"])
    db_session.commit()
    sync_entity_property_values(db_session, players["Ada"])
    db_session.commit()
    commit_boundary(db_session)
    after = _get(admin_client, project)

    assert computations == ["page", "page"]
    assert after.headers["etag"] != before.headers["etag"]
    assert _names(after)[0] == "Cal"


def test_a_caller_without_project_access_is_refused_even_when_bytes_are_stored(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
) -> None:
    _seed(db_session, project)
    assert _get(admin_client, project).status_code == 200

    refused = _get(admin_client, project, as_user=normal_user)

    assert refused.status_code in {403, 404}
    assert computations == ["page"]


def test_a_member_is_served_the_stored_bytes_and_authorization_still_runs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    owner = _get(admin_client, project)
    checks: list[str] = []
    original = entity_query.verify_project_capability

    def recorded(*args: Any, **kwargs: Any):
        checks.append("verify")
        return original(*args, **kwargs)

    monkeypatch.setattr(entity_query, "verify_project_capability", recorded)
    viewer = _get(admin_client, project, as_user=normal_user)

    assert viewer.status_code == 200
    assert checks == ["verify"]
    # Viewer and owner hold different capability classes, so they hold different entries.
    assert viewer.headers["etag"] != owner.headers["etag"]
    assert _names(viewer) == _names(owner)


def test_hits_record_the_disclosure_a_computed_read_records(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(db_session, project)
    events: list[tuple[str, Any]] = []

    def disclose(session, request, project_id, user, asset_type, asset_id, details):
        events.append(("disclosure", (str(project_id), asset_type, str(asset_id), details)))

    monkeypatch.setattr(entity_query, "record_entity_content_disclosure", disclose)

    _get(admin_client, project)
    computed, events[:] = list(events), []
    _get(admin_client, project)

    assert computed and computed[0][0] == "disclosure"
    assert events == computed


def test_a_branch_never_reads_mains_bytes_and_main_never_reads_the_branchs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
) -> None:
    from backend.tests.support.main_membership import create_branch as _branch

    _seed(db_session, project)
    branch = _branch(db_session, project, "Draft")
    with selected_branch_scope(branch.id):
        db_session.add(
            Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="player",
                canonical_name="Fay",
                aliases=["Fay"],
                properties={"position": "G", "rating": 0.99},
                mention_count=1,
                context_summary="",
                project_branch_id=branch.id,
            )
        )
        db_session.commit()
    commit_boundary(db_session)
    headers = {"X-Lodge-Branch-Id": str(branch.id)}

    main_first = _get(admin_client, project)
    branch_first = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), **PARAMS},
        headers=headers,
    )
    main_again = _get(admin_client, project)
    branch_again = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), **PARAMS},
        headers=headers,
    )

    assert "Fay" not in _names(main_first)
    assert "Fay" in _names(branch_first)
    assert main_again.content == main_first.content
    assert branch_again.content == branch_first.content
    assert main_first.headers["etag"] != branch_first.headers["etag"]
    assert computations == ["page", "page"]


def test_projects_do_not_share_entries(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    computations: list[str],
) -> None:
    _seed(db_session, project)
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        description="second project",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    db_session.add(
        Entity(
            project_id=other.id,
            tenant_id=other.tenant_id,
            entity_type="player",
            canonical_name="Zed",
            aliases=["Zed"],
            properties={"position": "G", "rating": 0.5},
            mention_count=1,
            context_summary="",
        )
    )
    db_session.commit()
    commit_boundary(db_session)

    first = _get(admin_client, project)
    second = _get(admin_client, other)

    assert _names(second) == ["Zed"]
    assert _names(first) != _names(second)
    assert computations == ["page", "page"]


def test_full_unprojected_pages_are_always_computed(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)
    params = {"project_id": str(project.id), "entity_type": "player", "limit": 10}

    first = admin_client.get("/api/ontology/entities/page", params=params)
    second = admin_client.get("/api/ontology/entities/page", params=params)

    assert computations == ["page", "page"]
    assert "etag" not in first.headers and "etag" not in second.headers


def test_a_failed_read_leaves_nothing_stored(
    admin_client: TestClient, db_session: Session, project: Project, read_cache_redis
) -> None:
    _seed(db_session, project)

    refused = _get(admin_client, project, cursor="not-a-cursor")

    assert refused.status_code == 422
    assert not [key for key in read_cache_redis.keys("*") if b":e:" in key]


def test_an_unavailable_cache_is_a_miss_not_an_error(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import redis as redis_module

    class Down:
        def __getattr__(self, name: str):
            def fail(*args: Any, **kwargs: Any):
                raise redis_module.ConnectionError("down")

            return fail

    monkeypatch.setattr(store, "_read_client", Down())
    monkeypatch.setattr(store, "_write_client", Down())
    _seed(db_session, project)

    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert computations == ["page", "page"]


def test_an_entry_larger_than_the_bound_is_not_stored(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "read_cache_max_entry_bytes", 16)
    _seed(db_session, project)

    _get(admin_client, project, limit=100)
    _get(admin_client, project, limit=100)

    assert computations == ["page", "page"]


def test_version_triggers_removed_means_no_cache(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A database without the triggers cannot version its data; it must not be cached."""
    _seed(db_session, project)
    db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    with schema_owner(db_session.connection()):
        db_session.execute(text("ALTER TABLE entities DISABLE TRIGGER trg_lodge_rcv_update"))
    # Seeding already asked once, and the answer is kept for a minute per process.
    monkeypatch.setattr(fence, "_triggers_checked_at", -1e9)

    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert computations == ["page", "page"]
    assert "etag" not in first.headers and "etag" not in second.headers


def test_a_redis_that_is_out_of_memory_is_a_miss_not_an_error(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
    read_cache_redis,
) -> None:
    """Redis is shared with the job broker and does not evict; a refused write is only a miss."""
    import redis as redis_module

    class Full:
        def __getattr__(self, name: str):
            return getattr(read_cache_redis, name)

        def set(self, *args: Any, **kwargs: Any):
            raise redis_module.ResponseError(
                "OOM command not allowed when used memory > 'maxmemory'."
            )

        def pipeline(self, *args: Any, **kwargs: Any):
            inner = read_cache_redis.pipeline(*args, **kwargs)

            class Refusing:
                def __getattr__(self, name: str):
                    return getattr(inner, name)

                def execute(self, *a: Any, **k: Any):
                    raise redis_module.ResponseError(
                        "OOM command not allowed when used memory > 'maxmemory'."
                    )

            return Refusing()

    monkeypatch.setattr(store, "_write_client", Full())
    _seed(db_session, project)

    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert computations == ["page", "page"]
    assert not [key for key in read_cache_redis.keys("*") if b":e:" in key]


def test_every_key_the_cache_writes_has_a_ttl(
    admin_client: TestClient, db_session: Session, project: Project, read_cache_redis
) -> None:
    _seed(db_session, project)
    _get(admin_client, project)
    _get(admin_client, project)

    keys = read_cache_redis.keys("*")

    assert keys
    assert all(read_cache_redis.ttl(key) > 0 for key in keys), keys


def test_the_cache_skips_writes_instead_of_exceeding_its_global_budget(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    monkeypatch: pytest.MonkeyPatch,
    read_cache_redis,
) -> None:
    _seed(db_session, project)
    stored = _get(admin_client, project, limit=10)
    used = int(read_cache_redis.get("lodge:rcache:v1:used"))
    monkeypatch.setattr(settings, "read_cache_global_budget_bytes", used + 100)

    _get(admin_client, project, limit=20)
    _get(admin_client, project, limit=20)
    again = _get(admin_client, project, limit=10)

    assert again.content == stored.content
    # limit=20 never fit, so it was computed both times; limit=10 stayed stored.
    assert computations == ["page", "page", "page"]
    assert len([key for key in read_cache_redis.keys("*") if b":e:" in key]) == 1
    assert int(read_cache_redis.get("lodge:rcache:v1:used")) == used


def test_reconcile_resets_the_byte_counter_to_what_redis_holds(
    admin_client: TestClient, db_session: Session, project: Project, read_cache_redis
) -> None:
    _seed(db_session, project)
    _get(admin_client, project, limit=10)
    _get(admin_client, project, limit=20)
    entries = [key for key in read_cache_redis.keys("*") if b":e:" in key]
    held = sum(
        len(read_cache_redis.get(key))
        + len(read_cache_redis.get(key.replace(b":e:", b":s:")))
        + 256
        for key in entries
    )
    read_cache_redis.set("lodge:rcache:v1:used", 10**9)
    read_cache_redis.hset("lodge:rcache:v1:sizes", "gone", 10**9)

    assert store.reconcile() == held

    assert int(read_cache_redis.get("lodge:rcache:v1:used")) == held
    assert not read_cache_redis.hexists("lodge:rcache:v1:sizes", "gone")
    assert read_cache_redis.ttl("lodge:rcache:v1:used") > 0


def test_a_failing_redis_trips_the_breaker_so_later_reads_skip_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    read_cache_redis,
) -> None:
    import redis as redis_module

    calls: list[str] = []

    class Slow:
        def get(self, *args: Any, **kwargs: Any):
            calls.append("get")
            raise redis_module.TimeoutError("slow")

    monkeypatch.setattr(store, "_read_client", Slow())
    _seed(db_session, project)

    first = _get(admin_client, project)
    second = _get(admin_client, project)

    assert first.status_code == second.status_code == 200
    assert calls == ["get"]


def test_every_parameter_of_the_route_is_part_of_the_key(monkeypatch) -> None:
    """A parameter added to the route changes the key without anyone listing it."""
    from types import SimpleNamespace

    from starlette.requests import Request

    from backend.api.ontology.entity_page_cache import page_spec

    route = next(
        route
        for route in entity_query.router.routes
        if getattr(route, "path", "") == "/entities/page" and "GET" in route.methods
    )
    names = {param.alias for param in route.dependant.query_params}
    assert {"project_id", "fields", "prop", "limit"} <= names

    def spec(**query: str) -> dict[str, list[str]]:
        request = Request(
            {
                "type": "http",
                "query_string": "&".join(f"{k}={v}" for k, v in query.items()).encode(),
                "headers": [],
            }
        )
        return page_spec(request)

    baseline = spec(project_id="p")
    for name in sorted(names - {"project_id"}):
        assert spec(project_id="p", **{name: "x"}) != baseline, name
    assert spec(project_id="p", brand_new_parameter="x") == baseline
    monkeypatch.setattr(
        route.dependant,
        "query_params",
        [*route.dependant.query_params, SimpleNamespace(alias="brand_new_parameter")],
    )
    assert spec(project_id="p", brand_new_parameter="x") != baseline
    monkeypatch.setattr(
        route.dependant,
        "dependencies",
        [
            *route.dependant.dependencies,
            SimpleNamespace(
                query_params=[SimpleNamespace(alias="new_dependency_parameter")], dependencies=[]
            ),
        ],
    )
    assert spec(project_id="p", new_dependency_parameter="x") != baseline


def test_an_unknown_parameter_reuses_the_same_entry(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    _seed(db_session, project)

    plain = _get(admin_client, project)
    extra = _get(admin_client, project, brand_new_parameter="x")

    assert plain.status_code == extra.status_code == 200
    assert computations == ["page"]
    assert extra.content == plain.content
    assert extra.headers["etag"] == gzip_etag(plain.headers["etag"])


def test_a_client_that_accepts_gzip_receives_the_stored_bytes_encoded(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    params = {"project_id": str(project.id), **PARAMS}
    miss = admin_client.get(
        "/api/ontology/entities/page", params=params, headers={"Accept-Encoding": "identity"}
    )

    gzipped = admin_client.get(
        "/api/ontology/entities/page", params=params, headers={"Accept-Encoding": "gzip"}
    )
    plain = admin_client.get(
        "/api/ontology/entities/page", params=params, headers={"Accept-Encoding": "identity"}
    )

    assert gzipped.headers["content-encoding"] == "gzip"
    assert "content-encoding" not in plain.headers
    assert gzipped.content == plain.content == miss.content
    assert gzipped.headers["etag"] == gzip_etag(miss.headers["etag"]) != plain.headers["etag"]
    assert "Accept-Encoding" in gzipped.headers["vary"]
    # The validator of either representation revalidates the other.
    for etag in (gzipped.headers["etag"], plain.headers["etag"]):
        revalidated = admin_client.get(
            "/api/ontology/entities/page", params=params, headers={"If-None-Match": etag}
        )
        assert revalidated.status_code == 304
