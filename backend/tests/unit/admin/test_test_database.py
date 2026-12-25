"""Safety checks for resetting the dedicated pytest database."""

from __future__ import annotations

import pytest

from backend.tests.support.test_database import migrate_test_database


def test_refuses_database_without_test_name() -> None:
    with pytest.raises(RuntimeError, match="not named for tests"):
        migrate_test_database("postgresql://127.0.0.1:5432/lodge_production")


def test_refuses_application_database_with_different_credentials(monkeypatch) -> None:
    monkeypatch.setenv("LODGE_DATABASE_URL", "postgresql://app@localhost:5432/lodge_test")
    with pytest.raises(RuntimeError, match="must not point at LODGE_DATABASE_URL"):
        migrate_test_database("postgresql://pytest@127.0.0.1:5432/lodge_test")
