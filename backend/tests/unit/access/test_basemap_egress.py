from __future__ import annotations

import uuid

import pytest

from backend.config import settings
from backend.core.sandbox import basemap_egress


def test_configured_hosts_ignore_blank_style_and_template_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        settings,
        "basemap_style_urls",
        {"dark": "https://styles.example.com/dark.json", "light": ""},
    )
    monkeypatch.setattr(
        settings,
        "basemap_tile_templates",
        {"terrain": "https://tiles.example.com/{z}/{x}/{y}.png", "light": ""},
    )

    assert basemap_egress.configured_basemap_hosts() == frozenset(
        {"styles.example.com", "tiles.example.com"}
    )


@pytest.mark.asyncio
async def test_effective_allowlist_reuses_the_cached_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    lookups = 0

    def project_hosts(session_factory: object, requested_project_id: uuid.UUID) -> frozenset[str]:
        nonlocal lookups
        assert callable(session_factory)
        assert requested_project_id == project_id
        lookups += 1
        return frozenset({"customer.example.com"})

    monkeypatch.setattr(basemap_egress, "project_egress_allowlist", project_hosts)
    monkeypatch.setattr(
        basemap_egress,
        "configured_basemap_hosts",
        lambda: frozenset({"maps.example.com"}),
    )
    basemap_egress.allowlist_cache.clear()

    expected = frozenset({"customer.example.com", "maps.example.com"})

    def session_factory() -> None:
        return None

    first = await basemap_egress.effective_basemap_allowlist(session_factory, project_id)
    second = await basemap_egress.effective_basemap_allowlist(session_factory, project_id)
    assert first == expected
    assert second == expected
    assert lookups == 1

    basemap_egress.allowlist_cache.clear()
