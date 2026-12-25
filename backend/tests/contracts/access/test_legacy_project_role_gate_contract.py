"""Ratchet: route gates move from role strings to capabilities and never back.

``verify_project_role`` asks whether the caller's role outranks a required role.
``verify_project_capability`` asks whether they hold the one thing the route needs.
Both resolve through the same engine, so they cannot disagree; the difference is
that a rank comparison forces every route to over-ask, which is what makes
per-engagement roles impossible.

Migrating all of them at once is ~200 call sites across ~90 files, each needing a
judgment about which capability the route actually requires. So they migrate in
batches, and this contract is what stops the pile from growing back while that
happens: the baseline file records how many legacy gates each file still has, and
this test fails if any count rises or any new file appears.

Lowering a number is the whole point. Raising one means a new route was written
against the old model, and the fix is to name a capability instead.
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

from backend.tests.contracts.access.production_sources import production_python_files

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[4]
BASELINE_PATH = Path(__file__).parent / "legacy_project_role_gate_baseline.txt"

LEGACY_GATE = "verify_project_role"
CAPABILITY_GATE = "verify_project_capability"


@functools.cache
def _read_baseline() -> dict[str, int]:
    """Parse the ratchet file, reporting the offending line rather than a bare
    ``ValueError`` — a typo in a 100-line file should not be a scavenger hunt."""
    baseline: dict[str, int] = {}
    for number, raw in enumerate(BASELINE_PATH.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(" ", 1)
        if len(parts) != 2 or not parts[0].isdigit():
            raise AssertionError(
                f"{BASELINE_PATH.name}:{number}: expected '<count> <path>', got {raw!r}"
            )
        baseline[parts[1]] = int(parts[0])
    return baseline


@functools.cache
def _count_legacy_gates() -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in production_python_files():
        source = path.read_text(encoding="utf-8")
        if LEGACY_GATE not in source:
            continue
        found = sum(
            1
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == LEGACY_GATE
        )
        if found:
            counts[str(path.relative_to(REPO_ROOT))] = found
    return counts


def test_no_new_role_string_gates() -> None:
    baseline = dict(_read_baseline())
    actual = dict(_count_legacy_gates())

    appeared = sorted(set(actual) - set(baseline))
    assert not appeared, (
        "These files gate on a role string and are not in the baseline. New routes "
        f"must call {CAPABILITY_GATE} with the capability they need: {appeared}"
    )

    grew = {
        path: (baseline[path], count) for path, count in actual.items() if count > baseline[path]
    }
    assert not grew, (
        "These files gained role-string gates. Name a capability instead, or if a "
        f"gate genuinely moved within the file, the counts must still not rise: {grew}"
    )


def test_baseline_has_no_stale_entries() -> None:
    """A migrated file must be removed from the baseline, and a reduced count lowered.

    Without this the ratchet would silently stop protecting anything: a file could
    be fully migrated, then regain gates up to its old number.
    """
    baseline = dict(_read_baseline())
    actual = dict(_count_legacy_gates())

    finished = sorted(path for path in baseline if path not in actual)
    assert not finished, (
        "These files no longer gate on a role string; remove them from "
        f"{BASELINE_PATH.name}: {finished}"
    )

    shrunk = {
        path: (baseline[path], actual[path])
        for path in baseline
        if path in actual and actual[path] < baseline[path]
    }
    assert not shrunk, (
        f"These counts are lower than the baseline; lower them in {BASELINE_PATH.name} "
        f"to lock the progress in: {shrunk}"
    )


# ``verify_project_capability(session, project_id, user_or_id, required_capability)``
_CAPABILITY_ARG_INDEX = 3


def _capability_argument(node: ast.Call, *, is_gate: bool) -> ast.expr | None:
    """The expression a gate call names its capability with, however it is passed.

    Reading only ``node.args`` was the original bug: eleven of the gates on main
    passed the capability as the ``required_capability`` KEYWORD or through a
    dispatch map, and every one of them skipped the check below entirely. A guard
    that silently covers most of its subject is the shape this program exists to
    avoid, so the argument is resolved the way the callee declares it.
    """

    for keyword in node.keywords:
        if keyword.arg == "required_capability":
            return keyword.value
    # Positionally the signature is (session, project_id, user, capability,
    # detail=...), so the capability is index 3. Scanning for the first string
    # CONSTANT instead -- the original approach -- silently returned None for
    # every call that passes a dispatch-map lookup or a parameter there, which
    # is precisely the set this guard was missing.
    if is_gate and len(node.args) > _CAPABILITY_ARG_INDEX:
        return node.args[_CAPABILITY_ARG_INDEX]
    # For a helper forwarding the capability, only the keyword above is a claim;
    # its own positional layout is its business.
    return None


def _assignments_to(tree: ast.Module, name: str) -> list[ast.expr]:
    """Every value assigned to ``name`` anywhere in the module, any scope.

    Scope is deliberately ignored. A same-named local in an unrelated function
    only causes MORE strings to be checked, never fewer, and this guard must err
    toward over-checking: the bug it exists to catch is a name nobody validated.
    """

    found: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and node.value is not None:
            targets: list[ast.expr] = list(node.targets)
            value: ast.expr = node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        elif isinstance(node, ast.For):
            # ``for required_capability in _BULK_ACTION_CAPABILITIES[action]:``
            # binds the name too. Per-action gating loops over the tuple, so
            # missing this form left the bulk route's capabilities unchecked.
            targets, value = [node.target], node.iter
        else:
            continue
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            found.append(value)
    return found


def _string_leaves(expr: ast.expr) -> list[str]:
    """String constants an expression claims as capabilities.

    A dict's KEYS are action names, not capabilities, so walking the whole node
    would report ``'approve'`` as missing from the catalog. Only values count.
    """

    sources = expr.values if isinstance(expr, ast.Dict) else [expr]
    return [
        leaf.value
        for source in sources
        for leaf in ast.walk(source)
        if isinstance(leaf, ast.Constant) and isinstance(leaf.value, str)
    ]


def _claimed_capabilities(tree: ast.Module, argument: ast.expr, depth: int = 0) -> list[str]:
    """Resolve a gate's capability argument to the names it can actually pass.

    Three forms occur on main and all three must be reachable:

    - a literal, positional or keyword;
    - a module-level dispatch map subscripted at the call
      (``_ACTION_CAPABILITY[action]``), which is deliberate design -- a route
      dispatching on an action must gate per action or one action's capability
      grants the others -- so the map's VALUES are checked;
    - a LOCAL bound to that lookup and passed on, which is how both real dispatch
      routes are written and the form that defeated three earlier attempts at
      this helper. Resolving it needs one hop through the assignment.

    A name that resolves to nothing here is a function parameter; its literal is
    caught at the call sites, which are matched by their ``required_capability``
    keyword rather than by the callee's name.
    """

    if depth > 2:
        return []
    if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
        return [argument.value]
    if isinstance(argument, ast.Subscript):
        return _claimed_capabilities(tree, argument.value, depth + 1)
    if isinstance(argument, ast.Name):
        claimed: list[str] = []
        for assigned in _assignments_to(tree, argument.id):
            if isinstance(assigned, (ast.Subscript, ast.Name)):
                claimed.extend(_claimed_capabilities(tree, assigned, depth + 1))
            elif isinstance(assigned, (ast.Dict, ast.Tuple, ast.List, ast.Constant)):
                claimed.extend(_string_leaves(assigned))
            # Anything else -- most importantly a CALL -- is not statically
            # knowable, and walking into it harvests unrelated strings as if they
            # were capability claims. Widening the guard without this produced
            # exactly that: ``required = _coerce_capability(raw.get("min_role")
            # or ...)`` reported its dict KEYS as missing capabilities.
        return claimed
    return []


def test_every_gate_literal_names_a_real_capability() -> None:
    """A typo'd capability literal must fail here, not at request time.

    ``verify_project_capability`` validates its argument at runtime, so a
    misspelled literal would raise on every request to that route instead of
    failing closed. This catches it statically.

    Note this is the narrow half of the guard. The catalog's docstring also wants
    "every capability has at least one gate", which cannot pass until the domains
    that own the remaining capabilities are migrated; the ratchet above is what
    tracks that work.
    """
    from backend.core.authz.capabilities import KNOWN_CAPABILITIES

    unknown: list[str] = []
    for path in production_python_files():
        source = path.read_text(encoding="utf-8")
        if CAPABILITY_GATE not in source:
            continue
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            is_gate = isinstance(node.func, ast.Name) and node.func.id == CAPABILITY_GATE
            # A helper that forwards ``required_capability`` into a gate is a
            # capability claim at ITS call sites, and those are the only place a
            # literal appears. Matching the keyword regardless of callee is what
            # makes the parameter case genuinely covered rather than merely
            # asserted to be -- a review proved the earlier comment saying so
            # was false, by planting a typo at one of those call sites.
            forwards = any(kw.arg == "required_capability" for kw in node.keywords)
            if not (is_gate or forwards):
                continue
            argument = _capability_argument(node, is_gate=is_gate)
            if argument is None:
                continue
            claimed = _claimed_capabilities(tree, argument)
            if not claimed:
                continue
            rel = path.relative_to(REPO_ROOT)
            for name in claimed:
                if name not in KNOWN_CAPABILITIES:
                    unknown.append(f"{rel}:{node.lineno}: {name!r}")

    assert not unknown, (
        "These gates name a capability that is not in the catalog. Add it to "
        f"backend/core/authz/capabilities.py or fix the literal: {unknown}"
    )
