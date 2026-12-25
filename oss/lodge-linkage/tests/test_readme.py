"""Every Python example in the README runs and prints exactly what it shows."""

from __future__ import annotations

import contextlib
import io
import re
from pathlib import Path

import pytest

README = Path(__file__).resolve().parent.parent / "README.md"
EXAMPLE = re.compile(
    r"```python\n(?P<code>.*?)```\s*\nIt prints:\n\n```text\n(?P<out>.*?)```", re.S
)


def readme_examples() -> list[tuple[str, str]]:
    return [(m["code"], m["out"]) for m in EXAMPLE.finditer(README.read_text(encoding="utf-8"))]


def test_every_python_block_has_its_output_shown() -> None:
    text = README.read_text(encoding="utf-8")
    assert len(readme_examples()) == text.count("```python\n") >= 2


@pytest.mark.parametrize("code, expected", readme_examples())
def test_readme_example_prints_what_it_shows(code: str, expected: str) -> None:
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        exec(compile(code, str(README), "exec"), {"__name__": "__readme__"})
    assert stdout.getvalue() == expected
