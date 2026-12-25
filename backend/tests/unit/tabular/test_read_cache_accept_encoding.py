"""Cached responses honour an explicit gzip refusal in Accept-Encoding."""

import pytest

from backend.api.ontology.read_cache import accepts_gzip_header

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("gzip, deflate, br", True),
        ("br;q=1.0, gzip;q=0.8", True),
        ("x-gzip", True),
        ("*", True),
        ("", False),
        ("identity", False),
        ("gzip;q=0", False),
        ("gzip;q=0.0, br", False),
        ("*;q=0", False),
        ("*;q=0, gzip;q=0.5", True),
        ("gzip;q=0, *", False),
        ("gzip;q=bogus", False),
    ],
)
def test_gzip_is_served_only_when_accepted_with_positive_quality(header, expected):
    assert accepts_gzip_header(header) is expected
