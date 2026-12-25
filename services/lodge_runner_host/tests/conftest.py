"""Shared fixtures for the runner host tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from lodge_runner_host.logs import remove_host_handlers
from lodge_runner_host.tests.fakes import FakeLodge


@pytest.fixture
def fake() -> FakeLodge:
    return FakeLodge()


@pytest.fixture(autouse=True)
def _clean_logging() -> Iterator[None]:
    yield
    remove_host_handlers()
