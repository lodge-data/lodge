"""Landing paths share the URL space with Lodge itself on a custom domain."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.enterprise.tenants.domain_landings import (
    RESERVED_SEGMENTS,
    InvalidLandingError,
    normalize_landing_path,
)

ROOT = Path(__file__).resolve().parents[4]


def test_every_top_level_frontend_route_is_reserved() -> None:
    source = (ROOT / "frontend" / "src" / "App.tsx").read_text()
    segments = {match.group(1) for match in re.finditer(r'path="/([a-z0-9-]+)', source)}
    assert segments, "no routes found; the pattern no longer matches App.tsx"
    assert segments <= RESERVED_SEGMENTS, sorted(segments - RESERVED_SEGMENTS)


def test_every_nginx_top_level_location_is_reserved() -> None:
    source = (ROOT / "nginx" / "app-server.conf").read_text()
    segments = {
        match.group(1) for match in re.finditer(r"location\s+(?:[=^~]+\s+)?/([a-z0-9-]+)", source)
    }
    assert segments <= RESERVED_SEGMENTS, sorted(segments - RESERVED_SEGMENTS)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("", "/"), ("/", "/"), ("scouting", "/scouting"), ("/Scouting/", "/scouting")],
)
def test_paths_are_canonical(raw: str, expected: str) -> None:
    assert normalize_landing_path(raw) == expected


@pytest.mark.parametrize("raw", ["/a/b", "/../x", "/x_y", "/-x", "/x-", "/%2e", "/" + "a" * 65])
def test_malformed_paths_are_refused(raw: str) -> None:
    with pytest.raises(InvalidLandingError):
        normalize_landing_path(raw)
