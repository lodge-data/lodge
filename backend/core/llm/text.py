"""Shared utilities for cleaning LLM output text."""

import re

_THINK_TAG_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
_UNCLOSED_THINK_TAG_RE = re.compile(r"<think>[\s\S]*$", re.IGNORECASE)


def strip_think_tags(text: str) -> str:
    """Remove ``<think>...</think>`` blocks from LLM output."""
    cleaned = _THINK_TAG_RE.sub("", text)
    return _UNCLOSED_THINK_TAG_RE.sub("", cleaned).strip()


class StreamingThinkTagStripper:
    """Incrementally suppress ``<think>`` blocks from streamed text.

    Some OpenAI-compatible providers stream hidden reasoning as ordinary
    content wrapped in ``<think>`` tags. Saving strips those tags, but the
    UI also needs the live SSE text cleaned before it renders. This parser
    holds partial tag prefixes across chunks so split tags do not leak.
    """

    _OPEN = "<think>"
    _CLOSE = "</think>"

    def __init__(self) -> None:
        self._pending = ""
        self._in_think = False
        self._emitted_visible = False
        self._suppress_leading_visible = False
        self.had_think_tag = False

    def push(self, chunk: str) -> str:
        if not chunk:
            return ""
        text = self._pending + chunk
        self._pending = ""
        output: list[str] = []
        index = 0
        while index < len(text):
            lower = text[index:].lower()
            if self._OPEN.startswith(lower) or self._CLOSE.startswith(lower):
                self._pending = text[index:]
                break
            if lower.startswith(self._OPEN):
                self.had_think_tag = True
                self._in_think = True
                index += len(self._OPEN)
                continue
            if lower.startswith(self._CLOSE):
                self.had_think_tag = True
                self._in_think = False
                if not self._emitted_visible:
                    self._suppress_leading_visible = True
                index += len(self._CLOSE)
                continue
            if not self._in_think:
                if self._suppress_leading_visible and text[index].isspace():
                    index += 1
                    continue
                self._suppress_leading_visible = False
                output.append(text[index])
                self._emitted_visible = True
            index += 1
        return "".join(output)

    def flush(self) -> str:
        pending = self._pending
        self._pending = ""
        if self._in_think:
            return ""
        return pending
