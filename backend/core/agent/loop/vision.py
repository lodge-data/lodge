"""Image content blocks for the agent loop (visual verification).

A tool that renders a deliverable (e.g. docx -> page PNGs) attaches the
images under the ``_vision_images`` key of its result: a list of
``data:image/...;base64,`` URLs. When the active model accepts image
input AND the transport can carry it, the loop surfaces those pages to
the model as an OpenAI-compatible multimodal ``user`` message so it can
*see* the rendered deliverable and iterate, instead of authoring blind.

Two deliberate constraints:

- Images ride in a ``user`` message, not the ``tool`` result message.
  OpenAI-compatible ``role: "tool"`` messages do not reliably accept
  image parts; ``user`` messages do, across providers.
- Images are ephemeral. Only the most recent render's pages stay in
  history (``strip_prior_vision_images`` collapses older ones back to a
  text breadcrumb) so base64 blobs don't accumulate and blow the
  context budget. The model has already reasoned about an older render
  by the time a newer one arrives.
"""

from __future__ import annotations

from typing import Any

VISION_IMAGE_KEY = "_vision_images"
VISION_CAPTION_KEY = "_vision_caption"
# Cap pages fed to the model per render — bounds tokens and matches the
# renderer's leading-page preview.
MAX_VISION_IMAGES = 4
# Flat per-image token allowance for budget estimation. A rendered page
# costs on the order of a few hundred vision tokens; this deliberate
# over-estimate makes image-bearing turns compact slightly earlier. It
# must NOT be the base64 char length, which is ~300x larger and would
# evict the images before the model ever sees them.
VISION_TOKENS_PER_IMAGE = 800

_DEFAULT_CAPTION = (
    "Rendered pages of the deliverable, for visual verification. Inspect every "
    "page: confirm each section, table, and placeholder is filled with real "
    "content, the layout is clean (no clipping, overlap, empty cells, or "
    "leftover template text), and the document reads as complete. If anything "
    "is wrong, fix the source and re-render before delivering."
)


def extract_vision_images(parsed_result: Any) -> list[str]:
    """Return the data-URL page images a tool attached, capped and validated."""
    if not isinstance(parsed_result, dict):
        return []
    raw = parsed_result.get(VISION_IMAGE_KEY)
    if not isinstance(raw, list):
        return []
    images = [url for url in raw if isinstance(url, str) and url.startswith("data:image/")]
    return images[:MAX_VISION_IMAGES]


def build_vision_user_message(parsed_result: Any) -> dict[str, Any] | None:
    """Build a multimodal ``user`` message from a tool result's page images.

    Returns ``None`` when the result carried no usable images.
    """
    images = extract_vision_images(parsed_result)
    if not images:
        return None
    caption = _DEFAULT_CAPTION
    if isinstance(parsed_result, dict):
        custom = parsed_result.get(VISION_CAPTION_KEY)
        if isinstance(custom, str) and custom.strip():
            caption = custom.strip()
    content: list[dict[str, Any]] = [{"type": "text", "text": caption}]
    for url in images:
        content.append({"type": "image_url", "image_url": {"url": url}})
    return {"role": "user", "content": content}


def strip_prior_vision_images(messages: list[dict[str, Any]]) -> None:
    """Collapse any prior image-bearing messages back to a text breadcrumb.

    Mutates ``messages`` in place. Call right before appending a new
    vision message so at most one render's pages live in history.
    """
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list) and _has_image_part(content):
            msg["content"] = _flatten_image_content(content)


def estimate_content_tokens(content: Any) -> int:
    """Token estimate for one message's content that does not explode on
    base64 image data. Text counts ~1 token / 4 chars; each image counts
    a flat allowance rather than its (huge) base64 length."""
    if isinstance(content, str):
        return len(content) // 4
    if isinstance(content, list):
        total = 0
        for part in content:
            if not isinstance(part, dict):
                total += len(str(part)) // 4
            elif part.get("type") == "image_url":
                total += VISION_TOKENS_PER_IMAGE
            else:
                total += len(str(part.get("text", ""))) // 4
        return total
    return len(str(content)) // 4


def _has_image_part(parts: list[Any]) -> bool:
    return any(isinstance(p, dict) and p.get("type") == "image_url" for p in parts)


def _flatten_image_content(parts: list[Any]) -> str:
    texts = [
        p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"
    ]
    image_count = sum(1 for p in parts if isinstance(p, dict) and p.get("type") == "image_url")
    base = "\n".join(t for t in texts if t)
    if image_count:
        suffix = f"[{image_count} rendered page image(s) omitted from earlier history]"
        base = f"{base}\n{suffix}" if base else suffix
    return base or "[rendered pages omitted from earlier history]"
