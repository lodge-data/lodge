from __future__ import annotations

from backend.core.tables.ingestion.core import sanitize_and_deduplicate_columns


def test_sanitize_and_deduplicate_columns_handles_suffix_collisions() -> None:
    assert sanitize_and_deduplicate_columns(["URL", "url", "url_1"]) == [
        "url",
        "url_1",
        "url_1_1",
    ]
