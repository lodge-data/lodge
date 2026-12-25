"""Publishing tests share the local test database for metered table setup."""

import pytest

from backend.core.db import session as db_session_module


@pytest.fixture(autouse=True)
def metering_session(monkeypatch, session_factory):
    monkeypatch.setattr(db_session_module, "_session_factory", session_factory)
