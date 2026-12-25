"""Freeze which ADMIN principal class reaches each administrative route.

``route_population_baseline.txt`` does this for project surfaces and is what made
150 project gates migrate without a lockout. The administrative surface had no
equivalent, which is why ``require_admin`` -- 281 route gates asking one boolean --
could not be split with confidence.

The classes are deliberately coarse, because only two exist:

``system_admin``          a NULL-tenant admin with no ambient tenant scope
``tenant_admin``          a tenant-scoped ``users.is_admin``, i.e. the customer's
                          own administrator, who holds the built-in
                          ``tenant_admin`` role via migration 0446

So a route reads as ``system_admin,tenant_admin`` or ``system_admin`` alone.
``require_admin`` admits both. ``require_tenant_capability(X)`` also admits both,
because ``tenant_admin`` holds every tenant capability -- which is exactly why a
conversion is a rename and can move in bulk. ``require_system_admin`` admits only
the first, so converting there is a NARROWING and shows up as a baseline diff that
a reviewer has to accept line by line.

Renaming a gate is free. Changing who reaches it fails and prints both sides.
"""

from __future__ import annotations

import ast
import pathlib

from backend.api.auth.tenant_capabilities import TENANT_CAPABILITY_GATES
from backend.core.authz.capabilities import TENANT_CAPABILITIES

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
BASELINE_PATH = pathlib.Path(__file__).with_name("admin_route_population_baseline.txt")

SYSTEM_ONLY = "system_admin"
BOTH = "system_admin,tenant_admin"
UNKNOWN = "?"

_ROUTE_DECORATORS = {"get", "post", "put", "patch", "delete", "head", "options"}
_SEARCH_ROOTS = ("backend/api", "backend/enterprise/api")


def _is_route(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for dec in node.decorator_list:
        call = dec if isinstance(dec, ast.Call) else None
        func = call.func if call else dec
        if isinstance(func, ast.Attribute) and func.attr in _ROUTE_DECORATORS:
            return True
    return False


def _add_api_route_names(tree: ast.Module) -> set[str]:
    """Functions registered with ``router.add_api_route(path, func, ...)``.

    A decorator is how almost every route in this codebase is declared, so a
    decorator-only walk reads as complete. It is not: three destructive
    projection-purge routes are registered imperatively, and they were invisible
    to this lock -- which means a gate change there would have been invisible too,
    on routes whose whole job is deleting projected output.
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if getattr(node.func, "attr", None) != "add_api_route":
            continue
        for arg in node.args:
            if isinstance(arg, ast.Name):
                names.add(arg.id)
    return names


def _gate_of(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """The admin principal class this route's dependencies admit, or None.

    Reads only ``Depends(...)`` defaults in the signature. A route with no admin
    dependency returns None and is absent from the baseline -- this contract is
    about the administrative surface, not every route.
    """
    found: set[str] = set()
    for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d]:
        if not (isinstance(default, ast.Call) and getattr(default.func, "id", None) == "Depends"):
            continue
        if not default.args:
            continue
        inner = default.args[0]
        # Depends(require_admin) / Depends(require_system_admin)
        name = getattr(inner, "id", None) or getattr(inner, "attr", None)
        if name in {"require_admin", "require_access_observer", "require_access_operator"}:
            # Governance observer/operator wrappers authenticate and require an explicit
            # tenant capability. Both administrator classes hold those capabilities;
            # API boundary contracts separately pin each wrapper's implementation.
            found.add(BOTH)
        elif name in {"require_system_admin", "verify_system_admin_user"}:
            found.add(SYSTEM_ONLY)
        # Depends(require_tenant_capability("x"))
        elif isinstance(inner, ast.Call):
            callee = getattr(inner.func, "id", None) or getattr(inner.func, "attr", None)
            # Every tenant gate admits the same two browser principal classes; the
            # confined variant differs only for project-scoped keys, which neither models.
            if callee not in TENANT_CAPABILITY_GATES:
                continue
            if not inner.args or not isinstance(inner.args[0], ast.Constant):
                # A computed capability cannot be read statically. Recorded as
                # unknown rather than guessed, and the baseline still pins it so
                # the site cannot change shape unnoticed.
                found.add(UNKNOWN)
            elif inner.args[0].value in TENANT_CAPABILITIES:
                found.add(BOTH)
            else:
                found.add(UNKNOWN)
    if not found:
        return None
    if UNKNOWN in found:
        return UNKNOWN
    # Several admin dependencies on one route are ANDed by FastAPI, so the
    # narrowest wins. system_admin is narrower than both.
    return SYSTEM_ONLY if SYSTEM_ONLY in found else BOTH


def _observed() -> dict[str, str]:
    out: dict[str, str] = {}
    for root in _SEARCH_ROOTS:
        for path in sorted((_REPO_ROOT / root).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            try:
                tree = ast.parse(path.read_text())
            except SyntaxError:  # pragma: no cover
                continue
            imperative = _add_api_route_names(tree)
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if not (_is_route(node) or node.name in imperative):
                    continue
                gate = _gate_of(node)
                if gate is None:
                    continue
                out[f"{path.relative_to(_REPO_ROOT)}:{node.name}"] = gate
    return out


def _baseline() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in BASELINE_PATH.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.rpartition(" ")
        entries[key] = value
    return entries


def test_no_admin_route_changes_who_can_reach_it() -> None:
    observed, baseline = _observed(), _baseline()
    changed = {
        key: (baseline[key], observed[key])
        for key in sorted(set(observed) & set(baseline))
        if baseline[key] != observed[key]
    }
    assert not changed, (
        "These administrative routes now admit a different principal class. "
        "'tenant_admin' is the CUSTOMER's own administrator, so losing it is a "
        "lockout of the people who administer that tenant, not a tightening. If "
        "the change is intended, update admin_route_population_baseline.txt in "
        f"the same commit so it is reviewable: {changed}"
    )


def test_the_baseline_covers_every_admin_route() -> None:
    observed, baseline = _observed(), _baseline()
    missing = sorted(set(observed) - set(baseline))
    stale = sorted(set(baseline) - set(observed))
    assert not missing, (
        f"Administrative routes absent from the baseline, so nothing pins who "
        f"reaches them: {missing}"
    )
    assert not stale, (
        f"Baseline entries for routes that no longer exist or no longer carry an "
        f"admin gate. Remove them so the lock keeps biting: {stale}"
    )


def test_the_classes_are_the_only_two_that_exist() -> None:
    """A third value would mean the model has drifted from the dependencies."""
    unexpected = sorted({v for v in _baseline().values()} - {SYSTEM_ONLY, BOTH, UNKNOWN})
    assert not unexpected, f"Unrecognised principal classes in the baseline: {unexpected}"
