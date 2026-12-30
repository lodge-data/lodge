"""Pictures a tool returns, and how each provider is shown them.

A tool that renders something (a document's pages, a running app) puts the
pictures under the ``_vision_images`` key of its result: a list of
``data:image/...;base64,`` URLs. When the active model accepts image input the
loop keeps them on the ``tool`` message that answers the call, under
``images``, so the model sees them as what the tool returned.

- The Responses API takes pictures inside a tool's output, so that is where
  they go.
- Chat Completions takes text only in a tool's output. There the pictures
  follow the tool results in a message that says Lodge sent it. A picture that
  arrives as a bare user message reads as a new request, and the model answers
  the picture in place of the person.

History is only ever added to. Taking a picture out of an earlier message would
break the provider's stored context for the run, so old pictures leave only
``drop_older_images``, and comparisons with that stored context ignore them.
"""

from __future__ import annotations

from typing import Any

VISION_IMAGE_KEY = "_vision_images"
VISION_CAPTION_KEY = "_vision_caption"
# Cap pages fed to the model per render — bounds tokens and matches the
# renderer's leading-page preview.
MAX_VISION_IMAGES = 4
# Pictures kept across a run. A picture is up to a few hundred kilobytes, and
# requests and stored transcripts carry every one that is kept.
MAX_KEPT_IMAGES = 8
# Flat per-image token allowance for budget estimation. A rendered page
# costs on the order of a few hundred vision tokens; this deliberate
# over-estimate makes image-bearing turns compact slightly earlier. It
# must NOT be the base64 char length, which is ~300x larger and would
# evict the images before the model ever sees them.
VISION_TOKENS_PER_IMAGE = 800

# Keys of a stored ``tool`` message. No provider accepts them as they are:
# each transport turns them into its own form.
IMAGES_KEY = "images"
IMAGES_NOTE_KEY = "images_note"
IMAGES_OMITTED_KEY = "images_omitted"

_DEFAULT_CAPTION = (
    "Rendered pages of the deliverable, for visual verification. Inspect every "
    "page: confirm each section, table, and placeholder is filled with real "
    "content, the layout is clean (no clipping, overlap, empty cells, or "
    "leftover template text), and the document reads as complete. If anything "
    "is wrong, fix the source and re-render before delivering."
)
_CHAT_IMAGES_PREFIX = (
    "Lodge sent this, not the person: the pictures returned by the tool call above. "
    "Use them to carry on with what the person asked for."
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


def without_vision_keys(parsed_result: Any) -> Any:
    """The result as text: its pictures travel beside it, not inside it."""
    if not isinstance(parsed_result, dict) or VISION_IMAGE_KEY not in parsed_result:
        return parsed_result
    return {
        key: value
        for key, value in parsed_result.items()
        if key not in {VISION_IMAGE_KEY, VISION_CAPTION_KEY}
    }


def tool_images(parsed_result: Any) -> dict[str, Any]:
    """What a ``tool`` message carries so the model sees the result's pictures."""
    images = extract_vision_images(parsed_result)
    if not images:
        return {}
    caption = parsed_result.get(VISION_CAPTION_KEY)
    note = caption.strip() if isinstance(caption, str) and caption.strip() else _DEFAULT_CAPTION
    return {IMAGES_KEY: images, IMAGES_NOTE_KEY: note}


def drop_older_images(messages: list[dict[str, Any]], *, keep: int = MAX_KEPT_IMAGES) -> None:
    """Keep the newest pictures, and say on older messages that theirs are gone."""
    kept = 0
    for index in range(len(messages) - 1, -1, -1):
        images = messages[index].get(IMAGES_KEY)
        if not images:
            continue
        kept += len(images)
        if kept > keep:
            rest = {
                key: value
                for key, value in messages[index].items()
                if key not in {IMAGES_KEY, IMAGES_NOTE_KEY}
            }
            messages[index] = {**rest, IMAGES_OMITTED_KEY: len(images)}


def tool_output(message: dict[str, Any]) -> str | list[dict[str, Any]]:
    """A ``tool`` message as the Responses API's ``function_call_output.output``."""
    content = message.get("content")
    text = "" if content is None else str(content)
    note = _note(message)
    images = message.get(IMAGES_KEY) or []
    if not note and not images:
        return text
    parts: list[dict[str, Any]] = [{"type": "input_text", "text": text}]
    if note:
        parts.append({"type": "input_text", "text": note})
    parts.extend({"type": "input_image", "image_url": url} for url in images)
    return parts


def newest_output_images(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Responses items to send again in full, carrying only the newest pictures."""
    kept = 0
    out = list(items)
    for index in range(len(items) - 1, -1, -1):
        output = items[index].get("output")
        if not isinstance(output, list):
            continue
        count = sum(1 for part in output if part.get("type") == "input_image")
        kept += count
        if count and kept > MAX_KEPT_IMAGES:
            text = without_output_images(items[index])["output"]
            message = {"content": text, IMAGES_OMITTED_KEY: count}
            out[index] = {**items[index], "output": tool_output(message)}
    return out


def without_output_images(item: dict[str, Any]) -> dict[str, Any]:
    """A Responses item as it compares with an earlier copy of itself.

    An old picture may since have been dropped from history. The rest of the
    tool's output has not changed, and the provider still holds the picture.
    """
    output = item.get("output")
    if item.get("type") != "function_call_output" or not isinstance(output, list):
        return item
    first = output[0] if output and isinstance(output[0], dict) else {}
    return {**item, "output": str(first.get("text") or "")}


def chat_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The history as Chat Completions accepts it.

    Every tool result of a batch must directly follow its call, so pictures
    wait until the batch ends.
    """
    if not any(_has_image_keys(message) for message in messages):
        return messages
    out: list[dict[str, Any]] = []
    waiting: list[dict[str, Any]] = []
    for message in messages:
        if waiting and message.get("role") != "tool":
            out.append(_chat_images_message(waiting))
            waiting = []
        if not _has_image_keys(message):
            out.append(message)
            continue
        plain = {
            key: value
            for key, value in message.items()
            if key not in {IMAGES_KEY, IMAGES_NOTE_KEY, IMAGES_OMITTED_KEY}
        }
        if message.get(IMAGES_KEY):
            waiting.append(message)
        else:
            plain["content"] = f"{plain.get('content') or ''}\n\n{_note(message)}"
        out.append(plain)
    if waiting:
        out.append(_chat_images_message(waiting))
    return out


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
            elif part.get("type") in {"image_url", "input_image"}:
                total += VISION_TOKENS_PER_IMAGE
            else:
                total += len(str(part.get("text", ""))) // 4
        return total
    return len(str(content)) // 4


def _has_image_keys(message: dict[str, Any]) -> bool:
    return any(message.get(key) for key in (IMAGES_KEY, IMAGES_NOTE_KEY, IMAGES_OMITTED_KEY))


def _note(message: dict[str, Any]) -> str:
    omitted = message.get(IMAGES_OMITTED_KEY)
    if omitted:
        return (
            f"[{omitted} picture(s) from this result are no longer attached. "
            "Run the tool again to look again.]"
        )
    return str(message.get(IMAGES_NOTE_KEY) or "")


def _chat_images_message(messages: list[dict[str, Any]]) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": _CHAT_IMAGES_PREFIX}]
    for message in messages:
        content.append({"type": "text", "text": _note(message)})
        content.extend(
            {"type": "image_url", "image_url": {"url": url}} for url in message[IMAGES_KEY]
        )
    return {"role": "user", "content": content}
