"""Strict expected failures for one check inside a test.

A scenario is built once and checked several ways (subtests), and each check
may be held back by a different open bug. ``known_bug(reason)`` is
``xfail(strict=True)`` for one block: the block failing reports the bug as an
expected failure; the block passing fails, so the entry is removed the day the
bug is fixed. ``known_bug(None)`` expects the block to pass.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest


@contextmanager
def known_bug(reason: str | None) -> Iterator[None]:
    if reason is None:
        yield
        return
    try:
        yield
    except AssertionError as failure:
        first_line = next(iter(str(failure).splitlines()), "")[:200]
        pytest.xfail(f"{reason} [{first_line}]")
    pytest.fail(f"[XPASS(strict)] fixed, remove the known bug: {reason}", pytrace=False)


__all__ = ["known_bug"]
