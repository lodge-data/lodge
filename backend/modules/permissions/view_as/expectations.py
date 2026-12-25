"""What a persona must open, and how what it opens has moved since it was accepted.

Pure functions over record ids, so the rules of the persona check read in one
place and are tested without a database.

An expectation is a hard rule an administrator writes for one persona and one
kind of record: it opens none of them, some, all, or at most a number. A
broken expectation is always raised, whatever approved it.

A snapshot keeps, per persona and kind of record, how much the persona opened:
none, all, or some (with exactly which). Drift compares a new snapshot with
the accepted one:

* accepted none: any record it opens now is drift;
* accepted all: any record it cannot open now is drift;
* accepted some: an accepted record it can no longer open, or a record that
  already existed when accepted and that it opens now, is drift. A record
  created since is not, because new records follow whatever pattern the rules
  give them; expectations are what hold new records to a rule.

A record deleted since it was accepted is never drift.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from backend.modules.assets.types import AssetKind

Expect = Literal["none", "some", "all", "at_most"]
EXPECTS: tuple[str, ...] = ("none", "some", "all", "at_most")
MAX_EXPECTATIONS = 100
# Every kind of record an expectation can name.
KINDS = frozenset(member.value for member in AssetKind)


class ExpectationError(ValueError):
    """An expectation an administrator wrote that cannot be checked."""


@dataclass(frozen=True)
class Expectation:
    group: str
    expect: Expect
    max: int | None = None

    def as_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"group": self.group, "expect": self.expect}
        if self.expect == "at_most":
            data["max"] = self.max
        return data

    def broken(self, opens: set[str], every: set[str]) -> list[str] | None:
        """The records that break it, sorted, or None when it holds.

        An expectation of some records that opens none is broken with no
        record to name, so it returns an empty list.
        """
        if self.expect == "none":
            return sorted(opens) if opens else None
        if self.expect == "all":
            missing = every - opens
            return sorted(missing) if missing else None
        if self.expect == "at_most":
            assert self.max is not None
            return sorted(opens) if len(opens) > self.max else None
        return [] if not opens else None


def parse_expectations(raw: Iterable[dict[str, Any]]) -> list[Expectation]:
    """Validate expectations as saved on a persona. Raises ``ExpectationError``."""
    parsed: dict[str, Expectation] = {}
    for item in raw:
        group = str(item.get("group") or "").strip()
        expect = item.get("expect")
        kind, _, entity_type = group.partition(":")
        if kind not in KINDS or not entity_type or len(group) > 300:
            raise ExpectationError(f"{group!r} is not a kind of record.")
        if expect not in EXPECTS:
            raise ExpectationError(f"Expect one of {', '.join(EXPECTS)}, not {expect!r}.")
        limit = item.get("max")
        if expect == "at_most":
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                raise ExpectationError(
                    "An 'at most' expectation needs a whole number of 0 or more."
                )
        elif limit is not None:
            raise ExpectationError("Only an 'at most' expectation takes a number.")
        if group in parsed:
            raise ExpectationError(f"{group} has two expectations; keep one.")
        parsed[group] = Expectation(group, expect, limit if expect == "at_most" else None)
    if len(parsed) > MAX_EXPECTATIONS:
        raise ExpectationError(f"A persona keeps at most {MAX_EXPECTATIONS} expectations.")
    return list(parsed.values())


def entry(opens: set[str], every: set[str], as_of: str) -> dict[str, Any]:
    """How much of one kind of record a persona opens, kept only as precisely as drift needs."""
    count, total = len(opens), len(every)
    coverage = "none" if count == 0 else "all" if count == total else "some"
    return {
        "coverage": coverage,
        "ids": sorted(opens) if coverage == "some" else [],
        "count": count,
        "total": total,
        "as_of": as_of,
    }


@dataclass(frozen=True)
class Drift:
    gained: list[str]
    lost: list[str]

    def __bool__(self) -> bool:
        return bool(self.gained or self.lost)


def drift(
    accepted: dict[str, Any], opens: set[str], every: set[str], created_since: set[str]
) -> Drift:
    """How what a persona opens moved from what was accepted.

    ``created_since`` names the records of ``opens`` created after
    ``accepted["as_of"]``; only an accepted "some" excuses them.
    """
    coverage = accepted["coverage"]
    if coverage == "none":
        return Drift(sorted(opens), [])
    if coverage == "all":
        return Drift([], sorted(every - opens))
    known = set(accepted["ids"])
    return Drift(sorted(opens - known - created_since), sorted((known & every) - opens))


def fingerprint(violations: list[dict[str, Any]], drifted: list[dict[str, Any]]) -> str | None:
    """sha256 of what is wrong, or None when nothing is, so one problem alerts once."""
    if not violations and not drifted:
        return None
    keep = ("persona_id", "group", "expect", "records", "gained", "lost")
    canonical = json.dumps(
        [
            [{key: item.get(key) for key in keep} for item in violations],
            [{key: item.get(key) for key in keep} for item in drifted],
        ],
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


__all__ = [
    "EXPECTS",
    "KINDS",
    "MAX_EXPECTATIONS",
    "Drift",
    "Expectation",
    "ExpectationError",
    "drift",
    "entry",
    "fingerprint",
    "parse_expectations",
]
