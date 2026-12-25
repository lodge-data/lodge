"""Recognize the Tailwind utilities the app compiler generates, without running it.

``tailwind_utilities.json`` is generated from the compiler's own design system
and kept current by ``appTailwindVocabulary.test.ts``. A class counts as a
utility only when its value fits its root (a number, fraction, theme color,
named or arbitrary value), so ``tab-panel`` with no CSS rule is still reported.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

_VOCABULARY_PATH = Path(__file__).with_name("tailwind_utilities.json")

_INTEGER = re.compile(r"\d+")
_DECIMAL = re.compile(r"\d+\.\d+")
_FRACTION = re.compile(r"\d+/\d+")
_ARBITRARY = re.compile(r"\[.+\]|\(.+\)")
# What may follow a slash: an opacity or line-height (bg-primary/50,
# text-sm/6), an arbitrary value, or a group or peer name (group/row).
_MODIFIER = re.compile(rf"[\w.-]+|{_ARBITRARY.pattern}")
_NAMED_GROUPS = frozenset({"group", "peer"})


@dataclass(frozen=True)
class _Root:
    integer: bool
    decimal: bool
    fraction: bool
    values: frozenset[str]


@dataclass(frozen=True)
class _Vocabulary:
    static: frozenset[str]
    roots: dict[str, _Root]
    longest_root: int


@cache
def _vocabulary() -> _Vocabulary:
    data = json.loads(_VOCABULARY_PATH.read_text(encoding="utf-8"))
    colors = frozenset(data["colors"])
    roots = {
        name: _Root(
            integer=root["integer"],
            decimal=root["decimal"],
            fraction=root["fraction"],
            values=frozenset(root["values"]) | (colors if root["colors"] else frozenset()),
        )
        for name, root in data["functional"].items()
    }
    return _Vocabulary(
        static=frozenset(data["static"]),
        roots=roots,
        longest_root=max(map(len, roots)),
    )


def utility_of(name: str) -> str:
    """The utility a class name applies, without its variants or important and negative marks.

    Variants split only on colons outside brackets, so ``bg-[url(a:b)]`` and
    ``[&:hover]:flex`` keep their arbitrary parts whole.
    """

    depth = 0
    start = 0
    for index, character in enumerate(name):
        if character in "[(":
            depth += 1
        elif character in "])":
            depth = max(depth - 1, 0)
        elif character == ":" and depth == 0:
            start = index + 1
    return name[start:].removeprefix("!").removesuffix("!").removeprefix("-")


def is_tailwind_utility(name: str) -> bool:
    """Whether the app compiler generates a rule for this class name."""

    utility = utility_of(name)
    if utility.startswith("[") and utility.endswith("]"):
        return True
    if _is_utility(utility):
        return True
    base, slash, modifier = utility.rpartition("/")
    if not slash or not _MODIFIER.fullmatch(modifier):
        return False
    return base in _NAMED_GROUPS or _is_utility(base)


def _is_utility(utility: str) -> bool:
    vocabulary = _vocabulary()
    if utility in vocabulary.static:
        return True
    # A class can name more than one root, as border-b-2 does border and
    # border-b. Try each split no longer than the longest root; the value
    # decides which root owns it.
    end = min(len(utility), vocabulary.longest_root + 1)
    for index, character in enumerate(utility[:end]):
        if character != "-":
            continue
        root = vocabulary.roots.get(utility[:index])
        if root is not None and _accepts(root, utility[index + 1 :]):
            return True
    return False


def _accepts(root: _Root, value: str) -> bool:
    return (
        value in root.values
        or (root.integer and _INTEGER.fullmatch(value) is not None)
        or (root.decimal and _DECIMAL.fullmatch(value) is not None)
        or (root.fraction and _FRACTION.fullmatch(value) is not None)
        or _ARBITRARY.fullmatch(value) is not None
    )
