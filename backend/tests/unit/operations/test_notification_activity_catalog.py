"""Static notification choices stay aligned with persisted event vocabulary."""

import asyncio

from backend.api.notifications.subscriptions import list_event_types
from backend.modules.events.registry import DOMAIN_EVENT_SPECS


def test_catalog_contains_every_current_event_without_legacy_aliases():
    rows = asyncio.run(list_event_types(_user=None))  # type: ignore[arg-type]
    expected = {spec.verb: spec for spec in DOMAIN_EVENT_SPECS if not spec.deprecated}
    assert {row.value for row in rows} == set(expected)
    for row in rows:
        spec = expected[row.value]
        assert (row.label, row.description, row.category) == (
            spec.label,
            spec.description,
            spec.category,
        )
