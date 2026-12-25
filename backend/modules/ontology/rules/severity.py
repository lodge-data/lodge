"""How loud a firing actually is, as opposed to how loud its rule declared it.

A rule's ``severity`` is an author's statement about what the situation MEANS
("a shipment sitting past its dwell threshold is a warning"). It is written
once, before anything has happened. What an operator needs on a map is a
statement about what happened THIS TIME, and those come apart in exactly the
cases that matter most:

  - THE FIRING FAILED. The rule woke, decided to act, and could not. Whatever
    the author declared, this is critical without exception, and the reason is
    not that the underlying situation got worse -- it may be unchanged. It is
    that the automation the project was relying on did not run, and NOBODY
    ELSE IS COMING. Every other path to noticing this object was the rule, and
    the rule is the thing that broke. A failed firing shown as ``info``
    because its author was relaxed about the happy path is the single way this
    feature could quietly stop being an alerting surface at all.

  - THE RUN FAILED. The rule proposed or executed an operation and the
    operation failed. Same argument one link down the chain: the work did not
    happen and its failure is recorded nowhere an operator is looking.

  - THE RUN IS WAITING FOR APPROVAL. Nothing is broken; something is BLOCKED,
    on a person. That is worth at least a warning, because the object is
    parked until someone acts and no clock is running that will unpark it.
    ``at least``: a critical rule whose run is waiting stays critical.

Escalation is ONE-WAY. Nothing here lowers a declared severity, and that is
deliberate: an author who wrote ``critical`` has said something about the
domain that a status code does not get to overrule. A ``succeeded`` firing of
a critical rule is still critical -- succeeding at telling you the tank is
empty does not make the tank less empty.

CATEGORICAL, NEVER NUMERIC. There is no score, no threshold, and no average.
The three levels are ordered only so that "at least" has a meaning; the order
is not a scale, and callers that want to rank a list should sort by this order
and then by time, not compute anything.
"""

from __future__ import annotations

from backend.models.knowledge.ontology_operations import REVIEW_PENDING_RUN_STATUSES
from backend.models.knowledge.operational_rules import (
    DEFAULT_RULE_SEVERITY,
    RULE_SEVERITIES,
)

#: Rank, for "at least" and for ordering a list. Not a score: the distance
#: between two levels is not a quantity and nothing may average these.
_RANK: dict[str, int] = {name: index for index, name in enumerate(RULE_SEVERITIES)}

SEVERITY_CRITICAL = "critical"
SEVERITY_WARNING = "warning"

#: Operation-run statuses that mean the work did not happen and will not
#: happen without intervention. ``cancelled`` is NOT here: somebody chose that,
#: so it is a decision rather than a failure.
_RUN_FAILED_STATUSES = frozenset({"failed"})

#: Operation-run statuses that mean the work is parked on a person.
_RUN_BLOCKED_STATUSES = frozenset(REVIEW_PENDING_RUN_STATUSES)


def severity_rank(severity: str) -> int:
    """Position in ``RULE_SEVERITIES``; unknown values rank as the default.

    An unrecognised value can only come from a row written before the CHECK
    constraint or from a hand edit, and treating it as the lowest level would
    be the wrong direction to guess in.
    """

    return _RANK.get(severity, _RANK[DEFAULT_RULE_SEVERITY])


def normalize_severity(severity: str | None) -> str:
    """A declared severity, or the default when it is absent or unrecognised."""

    if severity in _RANK:
        return str(severity)
    return DEFAULT_RULE_SEVERITY


def effective_severity(
    *,
    declared: str | None,
    firing_status: str,
    run_status: str | None,
) -> str:
    """What this particular firing should be shown as.

    ``run_status`` is None when the firing produced no run at all -- a skipped
    firing, or one whose effect never got as far as creating one. That is not
    an escalation on its own: a rule that declined to act is the rule working.
    """

    base = normalize_severity(declared)
    if firing_status == "failed":
        return SEVERITY_CRITICAL
    if run_status in _RUN_FAILED_STATUSES:
        return SEVERITY_CRITICAL
    if run_status in _RUN_BLOCKED_STATUSES:
        return at_least(base, SEVERITY_WARNING)
    return base


def at_least(severity: str, floor: str) -> str:
    """``severity`` raised to ``floor`` if it sits below it, never lowered."""

    return severity if severity_rank(severity) >= severity_rank(floor) else floor


def _quoted(values: frozenset[str]) -> str:
    return ", ".join(f"'{value}'" for value in sorted(values))


def severity_rank_sql(*, declared: str, firing_status: str, run_status: str) -> str:
    """:func:`effective_severity`'s RANK, as a SQL expression.

    A reader ordering a capped list has to order by the EFFECTIVE severity, not
    the declared one, or the cap keeps the newest rows instead of the ones that
    matter and a critical failure falls off the end of a busy project. Ordering
    is the only thing this is for: the severity a response carries is still
    computed by :func:`effective_severity`, so there is exactly one value in
    flight rather than two that can disagree about a single row.

    Generated from the same constants the Python path branches on, so the two
    cannot drift apart by editing one -- and pinned by a test that walks the
    whole cross product of (declared, firing status, run status) and asserts
    the database and the function agree on every cell.

    The three arguments are SQL EXPRESSIONS (a column reference, usually), not
    values, and they are never caller input.
    """

    declared_rank = " ".join(
        f"WHEN {declared} = '{name}' THEN {rank}" for name, rank in _RANK.items()
    )
    declared_rank_expr = f"CASE {declared_rank} ELSE {_RANK[DEFAULT_RULE_SEVERITY]} END"
    return f"""CASE
            WHEN {firing_status} = 'failed' THEN {_RANK[SEVERITY_CRITICAL]}
            WHEN {run_status} IN ({_quoted(_RUN_FAILED_STATUSES)})
                THEN {_RANK[SEVERITY_CRITICAL]}
            WHEN {run_status} IN ({_quoted(_RUN_BLOCKED_STATUSES)})
                THEN GREATEST({declared_rank_expr}, {_RANK[SEVERITY_WARNING]})
            ELSE {declared_rank_expr}
        END"""


__all__ = [
    "at_least",
    "effective_severity",
    "normalize_severity",
    "severity_rank",
    "severity_rank_sql",
]
