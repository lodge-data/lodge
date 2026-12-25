"""Record the analytics a test causes, without sending anything."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from backend.modules.analytics import client
from backend.modules.analytics.milestones import forget_reached_milestones


class RecordedAnalytics(list[dict[str, Any]]):
    """Every scrubbed message, in send order."""

    def named(self, event: str) -> list[dict[str, Any]]:
        return [message for message in self if message["event"] == event]


@pytest.fixture
def recorded_analytics() -> Iterator[RecordedAnalytics]:
    """Turn analytics on for one test, with a client that never sends."""

    recorded = RecordedAnalytics()
    test_client = client.build_client(
        api_key="phc_test", host="https://posthog.invalid", send=False, sink=recorded.append
    )
    client.install_client(test_client)
    forget_reached_milestones()
    try:
        yield recorded
    finally:
        client.install_client(None)
        forget_reached_milestones()
