"""Read the class names an app's JSX applies, from its className attributes."""

from __future__ import annotations

import re
from typing import Iterator

# A class attribute in JSX. Captures every string literal inside the value, so
# both className="a b" and className={cond ? 'a' : 'b'} are covered.
_CLASS_ATTRIBUTE = re.compile(r"className\s*=\s*(\{[^}]*\}|\"[^\"]*\"|'[^']*')", re.DOTALL)

# Class names that commonly come from outside the stylesheet.
_IGNORED_CLASS_NAMES = frozenset({"root"})

# Calls whose string arguments are class names. Any other call inside a
# className, such as buttonClass("primary"), takes values that are not classes.
_CLASS_HELPERS = frozenset({"clsx", "cn", "cx", "classNames", "classnames", "twMerge", "twJoin"})
_CLASS_PACKAGES = frozenset(
    {"clsx", "classnames", "tailwind-merge", "class-variance-authority", "tailwind-variants"}
)
# Anchored to a line start and bounded, so a long file of stray "import" words
# costs linear time on the write path rather than quadratic.
_PACKAGE_IMPORT = re.compile(
    r"^[ \t]*import[ \t]+([^;'\"]{1,500}?)\s+from\s+['\"]([^'\"\n]{1,214})['\"]",
    re.MULTILINE,
)
_IMPORTED_NAME = re.compile(r"(?:\bas\s+)?([A-Za-z_$][\w$]*)\s*(?=,|}|$)")
# One forward pass over a className expression: a string literal, a call opening
# (with its callee, if named), or a call closing.
_CLASS_EXPRESSION_TOKEN = re.compile(
    r"\"([^\"]*)\"|'([^']*)'|`([^`]*)`|(?:([A-Za-z_$][\w$.]*)\s*)?\(|\)"
)
# What follows a literal that is compared, not applied: status === 'approved'.
_COMPARED_AFTER = re.compile(r"\s*[=!]=")
# What follows a literal that is a lookup key, not a class: styles['primary'].
_KEY_AFTER = re.compile(r"\s*\]")


def class_names_used(content: str) -> set[str]:
    """Every static class name the file's className attributes apply."""

    names: set[str] = set()
    helpers = _class_helpers(content)
    for match in _CLASS_ATTRIBUTE.finditer(content):
        for text, callee in _class_literals(match.group(1)):
            if callee is not None and callee not in helpers:
                continue
            # A template literal with an interpolation is a dynamic name; the
            # static fragments around it are still worth checking.
            names.update(part for part in text.split() if "$" not in part)
    return {name for name in names if name not in _IGNORED_CLASS_NAMES}


def _class_helpers(content: str) -> frozenset[str]:
    """The common helper names plus whatever this file imports from a class package."""

    imported = {
        name
        for clause, package in _PACKAGE_IMPORT.findall(content)
        if package in _CLASS_PACKAGES
        for name in _IMPORTED_NAME.findall(clause.replace("{", ",").replace("*", ","))
    }
    return _CLASS_HELPERS | imported


def _class_literals(value: str) -> Iterator[tuple[str, str | None]]:
    """Each string literal that can be a class, and the function whose arguments hold it.

    A stack of open calls carries the callee, so the scan is linear in the
    expression however many literals it holds. Parentheses inside a literal are
    part of the literal, not a call. A literal that is only an operand, compared
    against a value or used as a lookup key, never reaches the class list.
    """

    calls: list[str | None] = []
    for token in _CLASS_EXPRESSION_TOKEN.finditer(value):
        double, single, template, callee = token.groups()
        text = next((part for part in (double, single, template) if part is not None), None)
        if text is not None:
            if not _is_operand(value, token.start(), token.end()):
                yield text, calls[-1] if calls else None
        elif token.group(0) == ")":
            if calls:
                calls.pop()
        else:
            calls.append(callee.rsplit(".", maxsplit=1)[-1] if callee else None)


def _is_operand(value: str, start: int, end: int) -> bool:
    """Whether the literal spanning start:end is compared or used as a key."""

    before = start - 1
    while before >= 0 and value[before].isspace():
        before -= 1
    preceding = value[max(before - 1, 0) : before + 1]
    if preceding in ("==", "!=") or _COMPARED_AFTER.match(value, end):
        return True
    return preceding.endswith("[") and _KEY_AFTER.match(value, end) is not None
