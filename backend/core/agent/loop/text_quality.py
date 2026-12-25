"""Text-shape helpers for the core agent loop.

The prose heuristics that used to live here are gone. They inspected the
model's own wording to decide whether work was finished, whether the
model was mid-thought, and whether an answer was malformed -- matching
phrase lists like "not exhaustive", "starter build", "let me ", and
"i'll ".

That approach only ever caught a model that happened to phrase itself
the way somebody had already written down, and it shipped a false
completion: a run delivered five rows of a seventy-one row roster, from
the wrong season, and reported "Goal completed and verified" because its
wording matched nothing on the list.

Codex does none of this. Its turn loop
(``codex-rs/core/src/session/turn.rs``) breaks on structural conditions
only -- no further tool calls, a stop hook, an error -- and never grades
its own output. Completion is judged separately, by an independent
reviewer reading artifacts; see
:mod:`backend.core.agent.verification`.

One structural check remains, below. It reads the *shape* of the stream, not
its wording: a tail of two dozen short lines drawn from a handful of distinct
strings is no longer an answer, whatever those strings say. One turn streamed
120 KB of "Let me run it." before the token cap ended it, and the operator
watched it spin for minutes.
"""

from __future__ import annotations

#: Non-empty lines examined at the tail of the stream.
REPETITION_WINDOW_LINES = 24
#: A window drawn from this many distinct lines or fewer is degenerate.
REPETITION_MAX_DISTINCT = 4
#: Lines longer than this are content (a table row, code), never a tic.
REPETITION_MAX_LINE_CHARS = 120
#: Only the tail is inspected; the caller runs this on newline-bearing chunks.
_TAIL_CHARS = 4096


def degenerate_repetition(text: str) -> bool:
    """True when the tail of ``text`` is a few short lines repeating."""

    lines = [stripped for line in text[-_TAIL_CHARS:].splitlines() if (stripped := line.strip())]
    if len(lines) < REPETITION_WINDOW_LINES:
        return False
    window = lines[-REPETITION_WINDOW_LINES:]
    if any(len(line) > REPETITION_MAX_LINE_CHARS for line in window):
        return False
    return len(set(window)) <= REPETITION_MAX_DISTINCT
