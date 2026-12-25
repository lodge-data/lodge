"""Who can reach each route, frozen. A gate may be renamed; its population may not.

This guard stops a re-gated route from locking out ordinary members.

Migrating a gate from a role rank to a capability is supposed to change the
*vocabulary* and not the *answer*. Reasoning about whether it did is easy to get
wrong, because the interesting fact is not in either gate call:

    ``storage_project_role`` maps "member", "viewer" AND "editor" all to the
    stored role ``"viewer"``, so the members UI only ever writes "viewer" or
    "admin" -- but it is NOT the only writer. ``POST /api/access/requests``
    validates ``requested_role`` against ``PROJECT_ROLES`` (which includes
    "editor") and approval calls ``add_member(role=row.requested_role)`` with no
    conversion, so an approved access request can persist ``"editor"``.

All three roles are therefore reachable, and this file derives ``STORED_ROLES``
from ``PROJECT_ROLES`` rather than naming them, so a fourth role cannot appear
without appearing here too.

The consequence that makes gate migrations dangerous is that "viewer" is not a
read-only tier: it is the storage role of **every** ordinary member. So re-gating
a ``viewer`` route onto a write-grade capability does not "remove access from
viewers", it **locks out every member**. Tests that authenticate
only as an admin stay green through that change.

The mirror case is just as easy to miss, and an earlier draft of this file shipped
it: assuming nothing stores "editor" and therefore treating an ``admin`` rank
check and a write-grade capability as the same population. They are not, because
of the access-request path above -- so mapping an admin-only route onto a
write-grade capability WIDENS it to any approved editor.

This contract computes, statically, which stored roles each gated route admits,
and freezes the answer. Renaming a gate is free; changing who gets in fails, and
the failure names the route and both populations. When a population change is
intended, the baseline is updated in the same commit -- which makes it a visible,
reviewable line in the diff instead of an inference nobody drew.
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

from backend.tests.contracts.access.production_sources import production_python_files

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
BASELINE_PATH = Path(__file__).parent / "route_population_baseline.txt"


def _stored_roles() -> tuple[str, ...]:
    """Every role a grant row can hold, taken from the model's own list.

    Derived rather than named. An earlier version hardcoded ``("viewer", "admin")``
    on the belief that nothing stores "editor"; the access-request approval path
    does, and that error made every admin-only route look identical to a
    write-grade one.
    """
    from backend.models.projects.members import PROJECT_ROLES

    return tuple(PROJECT_ROLES)


STORED_ROLES: tuple[str, ...] = _stored_roles()

GATES = {
    "verify_asset_capability",
    "verify_project_capability",
    "verify_project_access",
}

# Both helpers return the caller's project authz. A later ``authz.can(...)``
# still gates the action; a preliminary literal capability is not the whole gate.
AUTHZ_RESOLVERS = {"resolve_project_authz", "verify_project_capability"}

# A requirement that is computed rather than named literally. Kept as a distinct
# marker instead of a guess, and never intersected with a real population.
UNKNOWN = "?"


def _admits(gate: str, argument: str | None) -> frozenset[str]:
    """Which stored roles this one gate call lets through."""
    from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES

    if gate == "verify_project_access":
        # Opening the project needs project.read, plus the route's own
        # capability when it names one.
        needed = {"project.read", argument or "project.read"}
        return frozenset(role for role in STORED_ROLES if needed <= BUILTIN_ROLE_CAPABILITIES[role])
    if argument is None:
        # A gate whose requirement is computed rather than literal. Recorded as
        # unknown rather than guessed; the baseline still pins it, so the site
        # cannot change shape unnoticed.
        return frozenset({UNKNOWN})
    # The rank branch that used to live here died with the ranking front door and
    # the integer ladder it consulted: every gate names a capability now, so
    # admission is set membership in the stored role's built-in set.
    # test_legacy_role_helpers_are_gone is what stops a rank comparison returning
    # and needing this branch back.
    return frozenset(role for role in STORED_ROLES if argument in BUILTIN_ROLE_CAPABILITIES[role])


def _resolved_authz_admits(function: ast.AST) -> frozenset[str] | None:
    """The population a canonical authz resolver + ``.can`` gate admits, if any.

    ``None`` when the function does not gate this way. Exactly one literal
    ``.can`` capability admits the stored roles holding it; several ``.can``
    calls (alternatives or fallbacks) or a computed capability are unknown.
    """
    resolves = False
    checks: list[ast.Call] = []
    for inner in ast.walk(function):
        if not isinstance(inner, ast.Call):
            continue
        if getattr(inner.func, "id", None) in AUTHZ_RESOLVERS:
            resolves = True
        elif isinstance(inner.func, ast.Attribute) and inner.func.attr == "can":
            checks.append(inner)
    if not resolves or not checks:
        return None
    if len(checks) == 1 and checks[0].args:
        argument = checks[0].args[0]
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            return _admits("verify_project_capability", argument.value)
    return frozenset({UNKNOWN})


def _gate_argument(node: ast.Call) -> str | None:
    """The role or capability a gate call names, if it names one literally.

    Both gates take it as the fourth positional argument, or by keyword. A
    computed requirement returns ``None`` and is recorded as unknown rather than
    guessed.
    """
    if len(node.args) >= 4:
        fourth = node.args[3]
        if isinstance(fourth, ast.Constant) and isinstance(fourth.value, str):
            return fourth.value
        return None
    for keyword in node.keywords:
        if keyword.arg in {"required_role", "required_capability", "capability"}:
            if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                return keyword.value.value
            return None
    return None


@functools.cache
def _populations() -> dict[str, str]:
    """``file:function`` -> the stored roles it admits, intersected over its gates.

    Intersected, because a function that calls two gates admits only callers who
    clear both. That is what makes the bulk-review route (which requires approve
    AND execute) describable at all.
    """
    out: dict[str, str] = {}
    for path in production_python_files():
        source = path.read_text(encoding="utf-8")
        if not any(gate in source for gate in GATES | AUTHZ_RESOLVERS):
            continue
        tree = ast.parse(source)
        rel = path.relative_to(REPO_ROOT)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            # A gate's own definition resolves authz to implement the gate; it
            # is not a route behind one.
            resolved = None if node.name in GATES else _resolved_authz_admits(node)
            admitted: set[str] | None = None if resolved is None else set(resolved)
            for inner in ast.walk(node):
                if not isinstance(inner, ast.Call):
                    continue
                name = getattr(inner.func, "id", None)
                if name not in GATES:
                    continue
                reached = _admits(name, _gate_argument(inner))
                if UNKNOWN in reached or (admitted is not None and UNKNOWN in admitted):
                    # One unresolvable gate makes the whole function unresolvable.
                    # Intersecting the marker with a real set would silently yield
                    # the empty set and read as "nobody can reach this".
                    admitted = {UNKNOWN}
                    break
                admitted = set(reached) if admitted is None else (admitted & set(reached))
            if admitted is not None:
                out[f"{rel}:{node.name}"] = ",".join(sorted(admitted)) or "none"
    return out


@functools.cache
def _baseline() -> dict[str, str]:
    baseline: dict[str, str] = {}
    for number, raw in enumerate(BASELINE_PATH.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.rsplit(" ", 1)
        if len(parts) != 2:
            raise AssertionError(f"{BASELINE_PATH.name}:{number}: expected '<route> <roles>'")
        baseline[parts[0]] = parts[1]
    return baseline


def test_no_route_changes_who_can_reach_it() -> None:
    actual = _populations()
    baseline = _baseline()

    changed = {
        route: (baseline[route], population)
        for route, population in actual.items()
        if route in baseline and baseline[route] != population
    }
    assert not changed, (
        "These routes now admit a different set of STORED project roles. Remember "
        "that 'viewer' is the storage role of every ordinary member, so losing it "
        "is a member lockout, not a tightening. If the change is intended, update "
        f"{BASELINE_PATH.name} in the same commit so it is reviewable: {changed}"
    )


def test_new_gated_routes_are_recorded() -> None:
    """A new gated route joins the baseline, so its population is a reviewed decision."""
    actual = _populations()
    appeared = sorted(set(actual) - set(_baseline()))
    assert not appeared, (
        f"These gated routes are not in {BASELINE_PATH.name}. Add them with the "
        f"stored roles they admit: {[(r, actual[r]) for r in appeared]}"
    )


def test_the_baseline_has_no_stale_entries() -> None:
    """A route that lost its gate or was deleted must leave the baseline."""
    stale = sorted(set(_baseline()) - set(_populations()))
    assert not stale, (
        f"These entries in {BASELINE_PATH.name} no longer name a gated route; remove them: {stale}"
    )


def test_every_role_a_grant_row_can_hold_is_modelled() -> None:
    """The premise the whole file rests on, derived rather than assumed.

    The populations above are only meaningful if ``STORED_ROLES`` covers every
    value a grant row can actually hold. It is taken from ``PROJECT_ROLES``, which
    is what both writers validate against, so a new role cannot become grantable
    without widening every population computed here.
    """
    from backend.models.projects.members import PROJECT_ROLES

    assert set(STORED_ROLES) == set(PROJECT_ROLES), (
        "the grantable roles and this contract's model disagree"
    )
    # The specific writer that made the old two-role assumption wrong. Kept as a
    # test so the reason is discoverable from the failure, not just from history.
    assert "editor" in PROJECT_ROLES, (
        "an approved access request persists requested_role verbatim, so every "
        "value in PROJECT_ROLES is a reachable stored role"
    )


def test_branch_conditional_gates_admit_the_same_population() -> None:
    """Two gates on opposite branches of one ``if`` must admit the same set.

    ``_populations`` INTERSECTS every gate it finds in a function, which is
    right for gates a caller passes in sequence and wrong for gates a caller
    chooses between. When a route gates one way on the request body and another
    way otherwise, only one runs, so the reachable set is the UNION -- and the
    intersection reported to the baseline would be the stricter branch.

    That gap is silent in the dangerous direction. Widen one branch to a
    read-grade capability and the real behaviour becomes "anyone can reach the
    write path by picking the other input", while the intersection still reports
    the stricter branch and the frozen baseline still matches.

    Rather than teach the resolver control flow -- which would reclassify a dozen
    conditionally-gated routes from a stated population to "unresolvable", losing
    more than it gains -- this pins the narrow shape that is actually unsafe:
    divergent populations across the branches of one ``if``. Today exactly one
    route gates this way and both of its branches are govern, so the sets match.
    """

    divergent: list[str] = []
    for path in production_python_files():
        source = path.read_text(encoding="utf-8")
        if not any(gate in source for gate in GATES):
            continue
        rel = path.relative_to(REPO_ROOT)
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.If) or not node.orelse:
                continue
            sides = []
            for branch in (node.body, node.orelse):
                admitted: set[str] = set()
                for stmt in branch:
                    for inner in ast.walk(stmt):
                        if not isinstance(inner, ast.Call):
                            continue
                        if getattr(inner.func, "id", None) not in GATES:
                            continue
                        admitted |= set(_admits(inner.func.id, _gate_argument(inner)))
                sides.append(admitted)
            if all(sides) and sides[0] != sides[1]:
                divergent.append(
                    f"{rel}:{node.lineno}: branches admit {sorted(sides[0])} vs {sorted(sides[1])}"
                )

    assert not divergent, (
        "These routes gate differently on opposite branches of one if, so a caller "
        "picks which gate applies. The population baseline records the INTERSECTION "
        "and would not show the wider branch: " + "; ".join(divergent)
    )
