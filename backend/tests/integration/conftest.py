"""Integration-test conftest.

Overrides the session-level ``mock_httpx`` autouse fixture so live
HTTP calls (e.g. to the kernel service) go through unimpeded. The
default conftest installs respx with ``assert_all_mocked=True`` which
would block every real request.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _native_scratch_for_integration(native_scratch_for_small_tests: None) -> None:
    """Keep small integration fixtures independent of the host's free space."""


@pytest.fixture(autouse=True)
def mock_httpx():
    """Disable the global httpx interceptor for integration tests.

    Yielding ``None`` is fine -- no test in this tree reads the
    fixture's value; they only care that httpx is not blocked.
    """
    yield None
