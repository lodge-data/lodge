"""Tiny env-var parsing helper shared by the scoring backends.

No dependency on the rest of the ``candidates`` package, so both
``scoring_backends.py`` and ``llm_judge_dispatch.py`` can import it
one-way without risking a cycle.
"""

from __future__ import annotations

import os


def _positive_int_env(name: str, default: int) -> int:
    """A positive integer from ``name``, falling back to ``default`` when unset,
    non-integer, or non-positive. The shared parser for the resolver's tunable
    concurrency / batch-size knobs."""

    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default
