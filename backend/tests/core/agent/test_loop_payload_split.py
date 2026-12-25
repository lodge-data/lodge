"""Tool-result payload split: rendered page images surface to the UI.

`split_tool_result_payload` hides private `_`-prefixed keys from the UI, but a
verify/render tool's page images (under the private `_vision_images` key) must
reach the chat stream so the operator sees the same rendered pages the model
does. They are copied to a UI-visible `page_previews` key.
"""

from __future__ import annotations

from backend.core.agent.loop.messages import split_tool_result_payload


def test_page_previews_surface_from_private_vision_key() -> None:
    ui_result, llm_override = split_tool_result_payload(
        {
            "ok": True,
            "rendered_page_count": 4,
            "_vision_images": [
                "data:image/png;base64,AAAA",
                "data:image/png;base64,BBBB",
            ],
            "_vision_caption": "inspect the pages",
            "_llm_summary": "rendered 4 pages",
        }
    )
    assert ui_result["page_previews"] == [
        "data:image/png;base64,AAAA",
        "data:image/png;base64,BBBB",
    ]
    # Private keys stay hidden; the LLM summary override is still extracted.
    assert "_vision_images" not in ui_result
    assert "_vision_caption" not in ui_result
    assert ui_result["rendered_page_count"] == 4
    assert llm_override == "rendered 4 pages"


def test_no_previews_key_when_no_images() -> None:
    ui_result, _ = split_tool_result_payload({"ok": True})
    assert "page_previews" not in ui_result


def test_non_image_urls_are_filtered() -> None:
    ui_result, _ = split_tool_result_payload(
        {"_vision_images": ["data:image/png;base64,X", "http://evil", 123, None]}
    )
    assert ui_result["page_previews"] == ["data:image/png;base64,X"]


def test_non_dict_result_passes_through() -> None:
    ui_result, llm_override = split_tool_result_payload("plain string result")
    assert ui_result == "plain string result"
    assert llm_override is None
