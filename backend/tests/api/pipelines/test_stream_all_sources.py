"""The chat "view all sources" list projects the run's consulted source refs.

`_all_sources_for_ui` selects the minimal display fields and caps length, so
the full consulted set (beyond the per-claim citation cap) can be surfaced to
the UI without bloating the event or message metadata.
"""

from __future__ import annotations

from backend.api.research.stream import _MAX_UI_SOURCES, _all_sources_for_ui


def test_projects_display_fields_only() -> None:
    out = _all_sources_for_ui(
        [
            {
                "kind": "document",
                "id": "doc-1",
                "locator": {"page": 3},
                "label": "VW MDL 2672 Status Memo",
                "edge_type": "cites",
                "extra": "dropped",
            }
        ]
    )
    assert out == [
        {
            "kind": "document",
            "id": "doc-1",
            "locator": {"page": 3},
            "label": "VW MDL 2672 Status Memo",
        }
    ]


def test_skips_malformed_refs() -> None:
    out = _all_sources_for_ui(
        [
            {"kind": "document", "id": "ok"},
            {"kind": "document"},  # no id
            {"id": "no-kind"},
            "not-a-dict",
            {"kind": 123, "id": "bad-kind"},
        ]
    )
    assert [r["id"] for r in out] == ["ok"]
    assert out[0]["locator"] is None and out[0]["label"] is None


def test_caps_length() -> None:
    refs = [{"kind": "document", "id": f"doc-{i}"} for i in range(_MAX_UI_SOURCES + 50)]
    out = _all_sources_for_ui(refs)
    assert len(out) == _MAX_UI_SOURCES
