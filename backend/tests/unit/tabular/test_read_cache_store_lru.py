"""The read cache stays inside its budget by evicting what was hit least recently.

Redis is shared with the job broker and does not evict, so the cache enforces its
own budget. Expiry is not a correctness mechanism (an entry is served only at its
current data version), so the TTL is long and a full cache evicts instead of
refusing new work.
"""

from __future__ import annotations

import time

import pytest

from backend.config import settings
from backend.modules.ontology.read_cache import store

pytestmark = pytest.mark.unit

BODY = b"x" * 4_000


def _write(identity: str, *, recent: bool = True, spec: bool = True) -> bool:
    return store.write_entry(
        identity=identity,
        fence="1.1|",
        etag='"e"',
        details={"surface": "s"},
        gzip_body=BODY,
        spec={"project_id": identity} if spec else None,
        recent=recent,
    )


def _entry_size() -> int:
    store.write_client().flushall()
    _write("probe")
    return int(store.write_client().get("lodge:rcache:v1:used"))


def _held(redis_client) -> set[str]:
    return {key.decode().rsplit(":", 1)[-1] for key in redis_client.keys("lodge:rcache:v1:e:*")}


def _used(redis_client) -> int:
    return int(redis_client.get("lodge:rcache:v1:used") or 0)


def _accounted(redis_client) -> int:
    return sum(int(size) for size in redis_client.hvals("lodge:rcache:v1:sizes"))


@pytest.fixture
def room_for_two(monkeypatch: pytest.MonkeyPatch, read_cache_redis) -> int:
    size = _entry_size()
    read_cache_redis.flushall()
    monkeypatch.setattr(settings, "read_cache_global_budget_bytes", 2 * size + size // 2)
    return size


def test_the_default_ttl_is_seven_days_and_a_hit_renews_it(read_cache_redis) -> None:
    assert settings.read_cache_ttl_seconds == 7 * 86_400
    _write("a")
    read_cache_redis.expire("lodge:rcache:v1:e:a", 100)

    store.touch("a")

    assert 6 * 86_400 < read_cache_redis.ttl("lodge:rcache:v1:e:a") <= 7 * 86_400
    assert 6 * 86_400 < read_cache_redis.ttl("lodge:rcache:v1:s:a") <= 7 * 86_400


def test_a_full_cache_evicts_the_least_recently_hit_entry_instead_of_refusing(
    read_cache_redis, room_for_two: int
) -> None:
    assert _write("a") and _write("b")

    assert _write("c")

    assert _held(read_cache_redis) == {"b", "c"}
    assert not read_cache_redis.exists("lodge:rcache:v1:s:a")
    assert (
        _used(read_cache_redis)
        == _accounted(read_cache_redis)
        <= (settings.read_cache_global_budget_bytes)
    )


def test_a_hit_protects_an_entry_from_eviction(read_cache_redis, room_for_two: int) -> None:
    assert _write("a") and _write("b")
    time.sleep(0.01)
    store.touch("a")

    assert _write("c")

    assert _held(read_cache_redis) == {"a", "c"}


def test_touching_an_evicted_entry_does_not_bring_it_back_into_the_index(
    read_cache_redis, room_for_two: int
) -> None:
    assert _write("a") and _write("b") and _write("c")

    store.touch("a")

    assert read_cache_redis.zscore("lodge:rcache:v1:lru", "a") is None


def test_rewriting_an_entry_replaces_its_charge_instead_of_adding_to_it(
    read_cache_redis, room_for_two: int
) -> None:
    assert _write("a")
    first = _used(read_cache_redis)

    assert _write("a") and _write("a")

    assert _used(read_cache_redis) == first == _accounted(read_cache_redis)
    assert _held(read_cache_redis) == {"a"}


def test_an_entry_larger_than_the_whole_budget_is_not_stored_and_evicts_nothing_it_needs(
    read_cache_redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    size = _entry_size()
    read_cache_redis.flushall()
    monkeypatch.setattr(settings, "read_cache_global_budget_bytes", size // 2)

    assert not _write("a")

    assert _held(read_cache_redis) == set()
    assert _used(read_cache_redis) == 0


def test_a_refresh_does_not_renew_recency_but_a_visitor_does(
    read_cache_redis, room_for_two: int
) -> None:
    assert _write("a")
    old = read_cache_redis.zscore("lodge:rcache:v1:lru", "a")
    time.sleep(0.01)

    assert _write("a", recent=False)
    assert read_cache_redis.zscore("lodge:rcache:v1:lru", "a") == old

    assert _write("a", recent=True)
    assert read_cache_redis.zscore("lodge:rcache:v1:lru", "a") > old


def test_a_hit_is_recorded_at_most_once_per_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "read_cache_touch_seconds", 3_600)
    store._touched.clear()

    assert store.touch_due("a") is True
    assert store.touch_due("a") is False
    assert store.touch_due("b") is True

    monkeypatch.setattr(settings, "read_cache_touch_seconds", 0 + 1)
    store._touched["a"] -= 5

    assert store.touch_due("a") is True


def test_the_touch_memory_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    store._touched.clear()
    monkeypatch.setattr(store, "_MAX_TOUCH_MEMORY", 3)

    for index in range(10):
        store.touch_due(f"id-{index}")

    assert len(store._touched) <= 3


def test_recent_specs_come_most_recently_hit_first_inside_the_window(read_cache_redis) -> None:
    for identity in ("a", "b", "c"):
        assert _write(identity)
        time.sleep(0.01)
    read_cache_redis.zadd("lodge:rcache:v1:lru", {"a": time.time() - 10_000})

    recent = store.recent_specs(within_seconds=3_600, limit=10)

    assert [spec["identity"] for spec in recent] == ["c", "b"]
    assert store.recent_specs(within_seconds=3_600, limit=1)[0]["identity"] == "c"


def test_an_entry_whose_refresh_failed_waits_out_a_backoff(read_cache_redis) -> None:
    assert _write("a") and _write("b")

    store.mark_refresh_failed("b")

    assert [spec["identity"] for spec in store.recent_specs(within_seconds=3_600, limit=10)] == [
        "a"
    ]
    assert 0 < read_cache_redis.ttl("lodge:rcache:v1:f:b") <= 600


def test_forgetting_an_entry_removes_its_bytes_spec_and_accounting(read_cache_redis) -> None:
    assert _write("a") and _write("b")

    store.forget("a")

    assert _held(read_cache_redis) == {"b"}
    assert not read_cache_redis.exists("lodge:rcache:v1:s:a")
    assert read_cache_redis.zscore("lodge:rcache:v1:lru", "a") is None
    assert _used(read_cache_redis) == _accounted(read_cache_redis)


def test_reconcile_drops_index_rows_of_expired_entries_and_counts_specs(read_cache_redis) -> None:
    assert _write("a") and _write("b")
    read_cache_redis.delete("lodge:rcache:v1:e:a", "lodge:rcache:v1:s:a")

    total = store.reconcile()

    assert read_cache_redis.zscore("lodge:rcache:v1:lru", "a") is None
    assert read_cache_redis.zscore("lodge:rcache:v1:lru", "b") is not None
    assert total == _used(read_cache_redis) == _accounted(read_cache_redis)
    assert total == (
        read_cache_redis.strlen("lodge:rcache:v1:e:b")
        + read_cache_redis.strlen("lodge:rcache:v1:s:b")
        + 256
    )


def test_a_lease_is_held_by_one_caller_until_released(read_cache_redis) -> None:
    assert store.acquire_lease("p", seconds=60)
    assert not store.acquire_lease("p", seconds=60)

    store.release_lease("p")

    assert store.acquire_lease("p", seconds=60)


def test_a_redis_failure_while_evicting_is_a_miss_not_an_error(
    read_cache_redis, room_for_two: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    import redis

    assert _write("a") and _write("b")

    def boom(*_args, **_kwargs):
        raise redis.ConnectionError("down")

    monkeypatch.setattr(read_cache_redis, "zrange", boom)

    assert _write("c") is False
