"""Integration: HTTP 429 flow when an API key exceeds its
per-minute cap.

The rate limiter uses Redis directly (via ``get_redis``). The
test suite doesn't run a Redis container by default, so these
tests patch the Redis call-site to a process-local fake. We're
testing the auth-path integration (how the 429 surfaces +
Retry-After header shape), not Redis mechanics — those are
covered by the unit suite.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.api_keys import ApiKey

pytestmark = pytest.mark.integration


class _InMemoryRedis:
    """Stand-in passed through ``check_rate_limit``'s
    ``redis_client`` kwarg via a monkeypatched wrapper."""

    def __init__(self) -> None:
        self.store: dict[str, int] = {}

    def pipeline(self, transaction: bool = True):
        class _P:
            def __init__(self_p, store: dict[str, int]) -> None:
                self_p.store = store
                self_p.ops: list[tuple[str, str]] = []

            def incr(self_p, key: str):
                self_p.ops.append(("incr", key))
                return self_p

            def expire(self_p, key: str, _ttl: int):
                self_p.ops.append(("expire", key))
                return self_p

            def execute(self_p):
                out = []
                for op, key in self_p.ops:
                    if op == "incr":
                        self_p.store[key] = self_p.store.get(key, 0) + 1
                        out.append(self_p.store[key])
                    else:
                        out.append(True)
                return out

        return _P(self.store)


class TestRateLimitEnforcement:
    def test_429_after_cap(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Monkeypatch get_redis so the enforcer sees an in-memory
        # fake for the duration of this test — we verify the HTTP
        # shape, not Redis mechanics.
        fake = _InMemoryRedis()
        monkeypatch.setattr(
            "backend.core.clients.redis.get_redis",
            lambda: fake,
        )

        issued = admin_client.post(
            "/api/api-keys",
            json={"name": "rl-cap-2", "rate_limit_per_minute": 2},
        ).json()
        plaintext = issued["plaintext"]
        headers = {"Authorization": f"Bearer {plaintext}"}

        # First 2 requests must succeed.
        for _ in range(2):
            res = client.get("/api/auth/me", headers=headers)
            assert res.status_code == 200, res.text
        # 3rd request → 429 with Retry-After.
        res = client.get("/api/auth/me", headers=headers)
        assert res.status_code == 429, res.text
        assert "Retry-After" in res.headers
        retry_after = int(res.headers["Retry-After"])
        assert retry_after >= 1
        # X-RateLimit-Limit should reflect the configured cap.
        assert res.headers.get("X-RateLimit-Limit") == "2"
        assert res.headers.get("X-RateLimit-Remaining") == "0"

    def test_no_limit_key_always_admits(
        self,
        admin_client: TestClient,
        client: TestClient,
    ) -> None:
        # rate_limit_per_minute=None → no Redis round-trip + always admit.
        issued = admin_client.post(
            "/api/api-keys",
            json={"name": "rl-unlimited"},
        ).json()
        headers = {"Authorization": f"Bearer {issued['plaintext']}"}
        # Hit the endpoint many times — never 429.
        for _ in range(20):
            res = client.get("/api/auth/me", headers=headers)
            assert res.status_code == 200

    def test_zero_limit_key_freezes(
        self,
        admin_client: TestClient,
        client: TestClient,
    ) -> None:
        # rate_limit_per_minute=0 → freeze the key without
        # revocation. Useful for mid-investigation holds.
        issued = admin_client.post(
            "/api/api-keys",
            json={"name": "rl-frozen", "rate_limit_per_minute": 0},
        ).json()
        res = client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {issued['plaintext']}"},
        )
        assert res.status_code == 429

    def test_rate_limit_over_10000_rejected(
        self,
        admin_client: TestClient,
    ) -> None:
        # Pydantic ge=0/le=10000 on the Create model.
        res = admin_client.post(
            "/api/api-keys",
            json={"name": "rl-huge", "rate_limit_per_minute": 1_000_000},
        )
        assert res.status_code == 422

    def test_rate_limit_returned_on_list(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        issued = admin_client.post(
            "/api/api-keys",
            json={"name": "rl-in-list", "rate_limit_per_minute": 100},
        ).json()
        rows = admin_client.get("/api/api-keys").json()
        target = next((r for r in rows if r["id"] == issued["id"]), None)
        assert target is not None
        assert target["rate_limit_per_minute"] == 100
        # Verify DB column too.
        row = db_session.get(ApiKey, issued["id"])
        assert row is not None
        assert row.rate_limit_per_minute == 100
