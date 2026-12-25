"""Integration tests for the synthetic probe framework."""

from __future__ import annotations

import time as _time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.synthetic_probes import (
    ProbeResult,
    register_probe,
    run_all_probes,
)
from backend.modules.synthetic_probes.registry import _reset_for_tests

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _wipe_registry():
    """Each test starts with an empty probe registry so per-case
    fixtures don't leak across into other tests."""
    _reset_for_tests()
    yield
    _reset_for_tests()


@pytest.fixture(autouse=True)
def _wipe_results(db_session: Session):
    db_session.execute(text("DELETE FROM synthetic_probe_results"))
    db_session.commit()


class TestRegistry:
    def test_register_then_run(self, db_session: Session) -> None:
        called = []

        def _probe() -> ProbeResult:
            called.append(1)
            return ProbeResult(ok=True)

        register_probe("test_ok", _probe)
        rows = run_all_probes(db_session)
        assert len(rows) == 1
        assert rows[0].probe_name == "test_ok"
        assert rows[0].status == "ok"
        assert rows[0].error_text is None
        assert len(called) == 1

    def test_register_duplicate_rejected(self) -> None:
        def _p() -> ProbeResult:
            return ProbeResult(ok=True)

        register_probe("dup", _p)
        with pytest.raises(ValueError):
            register_probe("dup", _p)

    def test_failed_probe_records_error(self, db_session: Session) -> None:
        register_probe(
            "test_failed",
            lambda: ProbeResult(ok=False, error_text="custom failure"),
        )
        rows = run_all_probes(db_session)
        assert rows[0].status == "failed"
        assert rows[0].error_text == "custom failure"


class TestRunner:
    def test_probe_that_raises_is_recorded_as_failed(self, db_session: Session) -> None:
        def _explode() -> ProbeResult:
            raise RuntimeError("synthetic")

        register_probe("test_raise", _explode)
        rows = run_all_probes(db_session)
        assert len(rows) == 1
        assert rows[0].status == "failed"
        assert "RuntimeError" in (rows[0].error_text or "")

    def test_probe_timeout_is_recorded(self, db_session: Session) -> None:
        def _hang() -> ProbeResult:
            _time.sleep(60)
            return ProbeResult(ok=True)

        register_probe("test_hang", _hang)
        # Patch the timeout via the runner module so the test
        # finishes quickly.
        import backend.modules.synthetic_probes.runner as runner_mod

        original_timeout = runner_mod._PROBE_TIMEOUT_S
        runner_mod._PROBE_TIMEOUT_S = 1
        try:
            rows = run_all_probes(db_session)
        finally:
            runner_mod._PROBE_TIMEOUT_S = original_timeout

        assert rows[0].status == "failed"
        assert "timed out" in (rows[0].error_text or "")

    def test_one_failed_probe_does_not_block_others(self, db_session: Session) -> None:
        register_probe("a", lambda: ProbeResult(ok=False, error_text="a"))
        register_probe("b", lambda: ProbeResult(ok=True))
        register_probe("c", lambda: ProbeResult(ok=True))

        rows = run_all_probes(db_session)
        assert {r.probe_name for r in rows} == {"a", "b", "c"}
        statuses = {r.probe_name: r.status for r in rows}
        assert statuses == {"a": "failed", "b": "ok", "c": "ok"}


class TestEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/synthetic-probes")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/synthetic-probes")
        assert res.status_code == 403

    def test_lists_recorded_probes(self, admin_client: TestClient, db_session: Session) -> None:
        register_probe("list_probe_a", lambda: ProbeResult(ok=True))
        run_all_probes(db_session)

        res = admin_client.get("/api/admin/synthetic-probes")
        assert res.status_code == 200, res.text
        body = res.json()
        names = [r["probe_name"] for r in body["results"]]
        assert "list_probe_a" in names

    def test_invalid_limit_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/synthetic-probes?limit=0")
        assert res.status_code == 422
        res = admin_client.get("/api/admin/synthetic-probes?limit=10000")
        assert res.status_code == 422
