"""A database pool that stays full answers 503 with Retry-After, never a bare 500."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from backend.main import _database_pool_busy, app


def test_the_application_registers_the_pool_timeout_handler():
    assert app.exception_handlers[PoolTimeoutError] is _database_pool_busy


def test_pool_timeout_in_a_route_is_a_retryable_503_without_pool_statistics():
    probe = FastAPI()
    probe.add_exception_handler(PoolTimeoutError, _database_pool_busy)

    @probe.get("/exhausted")
    def exhausted() -> None:
        raise PoolTimeoutError(
            "QueuePool limit of size 5 overflow 5 reached, connection timed out, timeout 10.00"
        )

    response = TestClient(probe, raise_server_exceptions=False).get("/exhausted")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
    assert response.json() == {"detail": "The service is busy. Retry shortly."}
