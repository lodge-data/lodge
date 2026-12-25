from __future__ import annotations

import uuid

import pytest

from backend.modules.metering.database_sampler import _parse_pg_array, _relation_allocations

pytestmark = pytest.mark.unit


def test_parse_pg_array_handles_postgres_statistic_text() -> None:
    assert _parse_pg_array("{one,two}") == ["one", "two"]
    assert _parse_pg_array("{}") == []
    assert _parse_pg_array(None) == []


def test_relation_allocation_uses_physical_frequency_and_ignores_unknown_tenants() -> None:
    first = uuid.uuid4()
    second = uuid.uuid4()
    unknown = uuid.uuid4()

    result = _relation_allocations(
        physical_bytes=1_000,
        tenant_values=f"{{{first},{second},{unknown}}}",
        tenant_frequencies="{0.6,0.3,0.1}",
        known_tenants={first, second},
    )

    assert result == {first: 600, second: 300}
