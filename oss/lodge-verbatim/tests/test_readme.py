"""Every Python example in the README runs, and prints what the README says."""

from __future__ import annotations

import contextlib
import io
import re
from pathlib import Path

import pytest

README = (Path(__file__).resolve().parent.parent / "README.md").read_text()
BLOCKS = re.findall(r"```python\n(.*?)```", README, flags=re.S)


@pytest.mark.parametrize("block", BLOCKS, ids=[f"block{i}" for i in range(len(BLOCKS))])
def test_the_example_runs_and_prints_what_its_comments_say(block: str) -> None:
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        exec(compile(block, "README.md", "exec"), {})  # noqa: S102 - our own README

    expected = [
        comment.strip()
        for line in block.splitlines()
        if line.lstrip().startswith("print(") and "  # " in line
        for comment in [line.split("  # ", 1)[1]]
    ]
    lines = printed.getvalue().splitlines()
    for comment in expected:
        if comment.startswith("the original"):
            continue
        assert comment in lines


def test_the_searcher_example_prints_the_block_under_it() -> None:
    searcher_block = next(block for block in BLOCKS if "cited_quotes" in block)
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        exec(compile(searcher_block, "README.md", "exec"), {})  # noqa: S102

    after = README.split(searcher_block, 1)[1]
    shown = re.search(r"That prints:\n\n```\n(.*?)```", after, flags=re.S)
    assert shown is not None
    assert printed.getvalue() == shown.group(1)
