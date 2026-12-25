"""Integration tests for the public /api/status endpoint."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import backend.api.platform.status as status_module

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clear_cache():
    """Each test starts from an empty cache so the 10s TTL
    doesn't cross-contaminate assertions."""
    status_module._reset_cache_for_test()
    yield
    status_module._reset_cache_for_test()


class TestPublicStatus:
    def test_requires_no_auth(self, client: TestClient) -> None:
        """The whole point of this endpoint: users can check
        system health WITHOUT logging in. A 401 here would
        defeat the purpose."""
        res = client.get("/api/status")
        assert res.status_code == 200, res.text

    def test_happy_path_shape(self, client: TestClient) -> None:
        res = client.get("/api/status")
        body = res.json()
        assert "overall" in body
        assert body["overall"] in {"operational", "degraded", "down"}
        assert isinstance(body["components"], list)
        assert len(body["components"]) >= 1
        # Every component has name + status; ``message`` optional.
        for comp in body["components"]:
            assert comp["name"]
            assert comp["status"] in {"operational", "degraded", "down"}

    def test_no_operator_detail_leaks(self, client: TestClient) -> None:
        """Critical security invariant: unauth'd callers must
        NEVER see raw exception text, stack traces, version
        strings, or counters. Only user-facing status + short
        human message."""
        res = client.get("/api/status")
        body = res.json()
        for comp in body["components"]:
            # Allowed keys — a bug that added ``detail`` or
            # ``counters`` would be caught here.
            extra = set(comp.keys()) - {"name", "status", "message"}
            assert not extra, f"component {comp['name']!r} has unexpected keys: {extra}"
            # If a message is set, it must not look like a
            # Python exception / traceback.
            if comp.get("message"):
                msg = comp["message"]
                assert "Traceback" not in msg
                assert "Error:" not in msg  # exception-shaped leak
                assert 'File "' not in msg

    def test_cache_short_circuits_probes(self, client: TestClient) -> None:
        """First call probes; second call within the TTL
        must return the cached response without re-invoking
        ``_collect_status``. Protects the backing stores from
        a thundering-herd unauthenticated burst."""
        with patch.object(
            status_module,
            "_collect_status",
            wraps=status_module._collect_status,
        ) as spy:
            client.get("/api/status")
            client.get("/api/status")
            client.get("/api/status")
        assert spy.call_count == 1, f"expected 1 probe cycle, got {spy.call_count}"

    def test_overall_down_when_required_component_down(self) -> None:
        """``overall`` escalates to ``down`` when a required
        component (database, cache) is down. A degraded
        search alone should NOT flip overall to down."""
        from backend.api.platform.status import ComponentStatus, _collect_status

        with patch.object(
            status_module,
            "_probe_database",
            return_value=ComponentStatus(
                name="database",
                status="down",
                message="Database is unreachable; core functionality unavailable.",
            ),
        ):
            result = _collect_status()
        assert result.overall == "down"

    def test_overall_degraded_when_optional_component_degraded(self) -> None:
        """Search degraded + DB operational + Redis operational
        → overall should be ``degraded`` (users know something's
        off) not ``down`` (which would imply no one can work).
        Pin every probe's return so this test exercises the
        aggregation rule, not the live probes."""
        from backend.api.platform.status import ComponentStatus, _collect_status

        with (
            patch.object(
                status_module,
                "_probe_database",
                return_value=ComponentStatus(name="database", status="operational"),
            ),
            patch.object(
                status_module,
                "_probe_redis",
                return_value=ComponentStatus(name="cache", status="operational"),
            ),
            patch.object(
                status_module,
                "_probe_search",
                return_value=ComponentStatus(
                    name="search",
                    status="degraded",
                    message="Search is temporarily unavailable; other features work.",
                ),
            ),
            patch.object(
                status_module,
                "_probe_object_storage",
                return_value=None,
            ),
        ):
            result = _collect_status()
        assert result.overall == "degraded"

    def test_object_storage_construction_failure_surfaces_degraded(
        self,
    ) -> None:
        """Regression guard: when ``get_object_storage()`` raises
        (e.g. S3 backend configured without boto3), the tile
        must render as ``degraded``, not silently omit. A
        broken-but-configured feature is exactly what the
        public status page should surface; hiding it lets a
        user believe their deployment has no object storage
        at all."""
        from backend.api.platform.status import _collect_status

        with patch(
            "backend.modules.object_storage.get_object_storage",
            side_effect=RuntimeError("simulated S3BackendUnavailableError"),
        ):
            result = _collect_status()
        obj_tiles = [c for c in result.components if c.name == "object_storage"]
        assert len(obj_tiles) == 1
        assert obj_tiles[0].status == "degraded"
        assert obj_tiles[0].message is not None
        # No operator-detail leak (the simulated error text
        # must NOT appear in the user-facing message).
        assert "S3Backend" not in obj_tiles[0].message
        assert "RuntimeError" not in obj_tiles[0].message

    def test_disabled_optional_component_hidden(self) -> None:
        """When OpenSearch isn't enabled in settings, the tile
        is omitted entirely rather than rendered as
        "unavailable." A user's status page shouldn't show
        rows for features their deployment doesn't have."""
        from backend.api.platform.status import _collect_status

        with patch.object(
            status_module,
            "_probe_search",
            return_value=None,
        ):
            result = _collect_status()
        names = {c.name for c in result.components}
        assert "search" not in names
