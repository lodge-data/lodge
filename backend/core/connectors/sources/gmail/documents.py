"""Gmail thread-to-document normalization helpers."""

from __future__ import annotations

import base64
import binascii
import re
from html.parser import HTMLParser
from typing import Any

from backend.core.connectors.sources.gmail.config import (
    _DOCUMENT_TITLE_LIMIT,
    _json_list,
)
from backend.core.connectors.sources.gmail.outbox_scope import latest_inbound_message_at


def _thread_document_record(thread: dict[str, Any], *, fallback: dict[str, Any]) -> dict[str, Any]:
    thread_id = str(thread.get("id") or fallback.get("id") or "")
    history_id = str(thread.get("historyId") or fallback.get("historyId") or "")
    snippet = _clean_text(str(thread.get("snippet") or fallback.get("snippet") or ""))
    messages = [
        message for message in _json_list(thread.get("messages")) if isinstance(message, dict)
    ]
    subject = _first_message_header(messages, "subject") or _subject_from_snippet(snippet)
    title = _document_title(subject, thread_id)
    document_text = _thread_document_text(
        thread_id=thread_id,
        history_id=history_id,
        snippet=snippet,
        subject=subject,
        messages=messages,
    )
    latest_inbound = latest_inbound_message_at(thread)
    return {
        "id": thread_id,
        "historyId": history_id,
        "snippet": snippet,
        "subject": subject,
        "message_count": len(messages),
        "_lodge_document_title": title,
        "_lodge_document_text": document_text,
        "_lodge_document_metadata": {
            "gmail_thread_id": thread_id,
            "has_inbound_reply": latest_inbound is not None,
            "latest_inbound_at": latest_inbound.isoformat() if latest_inbound else None,
        },
    }


def _thread_document_text(
    *,
    thread_id: str,
    history_id: str,
    snippet: str,
    subject: str,
    messages: list[dict[str, Any]],
) -> str:
    lines = ["Gmail thread"]
    if subject:
        lines.append(f"Subject: {subject}")
    if thread_id:
        lines.append(f"Thread ID: {thread_id}")
    if history_id:
        lines.append(f"History ID: {history_id}")
    if snippet:
        lines.extend(["", f"Thread snippet: {snippet}"])

    message_sections = [
        _message_document_text(message, index=index)
        for index, message in enumerate(messages, start=1)
    ]
    message_sections = [section for section in message_sections if section]
    if message_sections:
        lines.extend(["", *message_sections])

    text = "\n".join(lines)
    if _has_body_text(message_sections) or snippet:
        return text.strip()
    return f"Gmail thread {thread_id or 'unknown'} had no readable message body."


def _message_document_text(message: dict[str, Any], *, index: int) -> str:
    headers = _message_headers(message)
    parts = [f"Message {index}"]
    for header_name, label in (
        ("from", "From"),
        ("to", "To"),
        ("cc", "Cc"),
        ("date", "Date"),
        ("subject", "Subject"),
    ):
        value = headers.get(header_name)
        if value:
            parts.append(f"{label}: {value}")

    body = _message_body_text(message)
    if body:
        parts.extend(["", body])
    elif message.get("snippet"):
        parts.extend(["", f"Snippet: {_clean_text(str(message['snippet']))}"])
    return "\n".join(parts).strip()


def _message_body_text(message: dict[str, Any]) -> str:
    payload = message.get("payload")
    if not isinstance(payload, dict):
        return ""
    plain_parts, html_parts = _payload_text_parts(payload)
    plain = _clean_text("\n\n".join(part for part in plain_parts if part))
    html_text = _clean_text("\n\n".join(part for part in html_parts if part))
    # Prefer plain text, unless the HTML part says materially more: alert and
    # digest senders (F5Bot, for one) put the matched text only in the HTML,
    # so keeping plain text silently dropped the content that mattered.
    if html_text and _word_count(html_text) >= _word_count(plain) + _RICHER_HTML_MARGIN:
        return html_text
    return plain or html_text


# An absolute margin, not a ratio: alert senders pad the plain part with
# long ads, so a short excerpt that exists only in the HTML never reached a
# proportional threshold.
_RICHER_HTML_MARGIN = 5
_URL_RE = re.compile(r"https?://\S+")


def _word_count(text: str) -> int:
    return len(_URL_RE.sub(" ", text).split())


def _payload_text_parts(payload: dict[str, Any]) -> tuple[list[str], list[str]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []

    mime_type = str(payload.get("mimeType") or "").split(";")[0].lower()
    decoded = _decode_body(payload)
    if decoded:
        if mime_type == "text/plain":
            plain_parts.append(decoded)
        elif mime_type == "text/html":
            html_parts.append(_html_to_text(decoded))

    for child in _json_list(payload.get("parts")):
        if not isinstance(child, dict):
            continue
        child_plain, child_html = _payload_text_parts(child)
        plain_parts.extend(child_plain)
        html_parts.extend(child_html)

    return plain_parts, html_parts


def _decode_body(payload: dict[str, Any]) -> str:
    body = payload.get("body")
    if not isinstance(body, dict):
        return ""
    data = body.get("data")
    if not isinstance(data, str) or not data:
        return ""
    try:
        padded = data + ("=" * (-len(data) % 4))
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError, UnicodeEncodeError):
        return ""
    try:
        return raw.decode(_payload_charset(payload), errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _payload_charset(payload: dict[str, Any]) -> str:
    headers = _headers_from_list(payload.get("headers"))
    content_type = headers.get("content-type", "")
    match = re.search(r"charset=[\"']?([^;\"']+)", content_type, flags=re.IGNORECASE)
    return match.group(1).strip() if match else "utf-8"


def _message_headers(message: dict[str, Any]) -> dict[str, str]:
    payload = message.get("payload")
    if not isinstance(payload, dict):
        return {}
    return _headers_from_list(payload.get("headers"))


def _headers_from_list(headers: Any) -> dict[str, str]:
    result: dict[str, str] = {}
    for header in _json_list(headers):
        if not isinstance(header, dict):
            continue
        name = header.get("name")
        value = header.get("value")
        if isinstance(name, str) and isinstance(value, str):
            result[name.lower()] = value.strip()
    return result


def _first_message_header(messages: list[dict[str, Any]], header_name: str) -> str:
    for message in messages:
        value = _message_headers(message).get(header_name.lower())
        if value:
            return value
    return ""


def _subject_from_snippet(snippet: str) -> str:
    if not snippet:
        return ""
    return snippet[:_DOCUMENT_TITLE_LIMIT].strip()


def _document_title(subject: str, thread_id: str) -> str:
    base = subject or f"Gmail thread {thread_id or 'unknown'}"
    base = _clean_text(base).replace("\n", " ")
    if len(base) > _DOCUMENT_TITLE_LIMIT:
        base = f"{base[: _DOCUMENT_TITLE_LIMIT - 1].rstrip()}..."
    return f"Gmail: {base}"


def _clean_text(value: str) -> str:
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in value.splitlines()]
    compact: list[str] = []
    blank = False
    for line in lines:
        if line:
            compact.append(line)
            blank = False
        elif compact and not blank:
            compact.append("")
            blank = True
    return "\n".join(compact).strip()


def _html_to_text(value: str) -> str:
    parser = _HtmlToTextParser()
    parser.feed(value)
    parser.close()
    return _clean_text("".join(parser.parts))


def _has_body_text(message_sections: list[str]) -> bool:
    return any("\n\n" in section for section in message_sections)


class _HtmlToTextParser(HTMLParser):
    _BLOCK_TAGS = {
        "br",
        "div",
        "p",
        "li",
        "tr",
        "table",
        "section",
        "article",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "pre",
        "blockquote",
    }
    _SKIP_TAGS = {"script", "style"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0
        # (href, index into parts where the link text starts) per open <a>.
        self._links: list[tuple[str, int]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "a":
            href = dict(attrs).get("href") or ""
            self._links.append((href, len(self.parts)))
        if tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "a" and self._links:
            # Keep where a link goes: the text alone loses the destination.
            href, start = self._links.pop()
            text = "".join(self.parts[start:]).strip()
            if href.startswith(("http://", "https://")) and href != text:
                self.parts.append(f" ({href})")
        if tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)


def _thread_subtitle(thread: dict[str, Any]) -> str:
    history_id = thread.get("historyId")
    if history_id:
        return f"history {history_id}"
    return "Gmail thread"
