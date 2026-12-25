"""Persisted research events keep only the most recent render's page previews.

The live stream shows every render, but storing all of them in message
metadata would pile megabytes of base64 into the payload loaded on every
conversation open. `_bound_persisted_page_previews` collapses all but the last.
"""

from __future__ import annotations

from backend.api.research.stream import _bound_persisted_page_previews


def _previews(*urls: str) -> dict:
    return {"type": "tool_result", "result": {"ok": True, "page_previews": list(urls)}}


def test_only_latest_render_keeps_previews() -> None:
    events = [
        {"type": "text", "text": "drafting"},
        _previews("data:image/png;base64,OLD1", "data:image/png;base64,OLD2"),
        {"type": "tool_result", "result": {"ok": True}},
        _previews("data:image/png;base64,NEW1"),
    ]
    _bound_persisted_page_previews(events)

    # Earlier render collapsed to a count, no base64 retained.
    assert "page_previews" not in events[1]["result"]
    assert events[1]["result"]["page_previews_omitted"] == 2
    # Latest render keeps its images.
    assert events[3]["result"]["page_previews"] == ["data:image/png;base64,NEW1"]


def test_single_render_is_untouched() -> None:
    events = [_previews("data:image/png;base64,ONLY")]
    _bound_persisted_page_previews(events)
    assert events[0]["result"]["page_previews"] == ["data:image/png;base64,ONLY"]


def test_no_previews_is_a_noop() -> None:
    events = [
        {"type": "text", "text": "hi"},
        {"type": "tool_result", "result": {"ok": True}},
    ]
    before = [dict(e) for e in events]
    _bound_persisted_page_previews(events)
    assert events == before
