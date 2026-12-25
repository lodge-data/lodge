"""Streaming text-delta batching for the core agent loop."""

# ``text_delta`` batching: flush pending visible text when it reaches a
# sentence boundary, grows past the char cap, or the interval elapses.
# Keeps SSE frame counts sane without making first paint feel laggy.
TEXT_DELTA_FLUSH_INTERVAL_SECONDS = 0.15
TEXT_DELTA_FLUSH_MAX_CHARS = 160
_SENTENCE_BOUNDARY_CHARS = (".", "!", "?", "\n", ":")


def _text_delta_ready(pending: str, elapsed_seconds: float) -> bool:
    """Return whether buffered visible text should flush as a ``text_delta``."""
    if not pending:
        return False
    if elapsed_seconds >= TEXT_DELTA_FLUSH_INTERVAL_SECONDS:
        return True
    if len(pending) >= TEXT_DELTA_FLUSH_MAX_CHARS:
        return True
    return pending.rstrip(" ").endswith(_SENTENCE_BOUNDARY_CHARS)
