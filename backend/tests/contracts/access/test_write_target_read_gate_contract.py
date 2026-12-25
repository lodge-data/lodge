"""An ontology write route that loads its target by id runs the read gates first.

``test_write_read_gate_contract`` proves the gates through HTTP for the routes
that exist. This pass keeps the next route honest. Within ``backend/api/ontology``
a handler registered for POST, PATCH, PUT or DELETE that is gated on
``ontology.data.write`` and loads an ``Entity`` or ``EntityRelationship`` with
``session.get`` -- in its own body or through a helper in the same module --
must reach ``enforce_object_operation`` with the literal ``write`` operation
before its first commit. It checks that operation and object-level read gates,
answering as a missing record does. Without it a caller ``GET`` hides the record
from could still change it, or learn by writing that it exists.

The gate is credited through helpers by name across ``backend/api``, as the
render-emitter contract does: a helper that stops calling it drops out of the
set, and its callers are reported again. Loads are followed only within a module,
because helper names repeat across the API and following them by name flags
routes that never load a target. Operation-run routes are authorized by their
own ``operation.run.*`` capabilities and are not in this population.
"""

from __future__ import annotations

import ast

import pytest

from backend.tests.contracts.access.test_marking_property_redaction_contract import (
    _BACKEND,
    _REPO_ROOT,
    _production_python_files,
)

pytestmark = pytest.mark.contract

_GATE = "enforce_object_operation"
_WRITE_CAPABILITY = "ontology.data.write"
_TARGET_MODELS = {"Entity", "EntityRelationship"}
_WRITE_METHODS = {"post", "patch", "put", "delete"}
_SCOPE = _BACKEND / "api" / "ontology"

# Handlers that load a target and reach no gate, each with the reason that is
# safe. Keyed ``path::function``.
WRITE_TARGET_EXEMPT: dict[str, str] = {}

Function = ast.FunctionDef | ast.AsyncFunctionDef


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    if name == _GATE and not any(
        keyword.arg == "operation"
        and isinstance(keyword.value, ast.Constant)
        and keyword.value.value == "write"
        for keyword in call.keywords
    ):
        return None
    return name


def _functions(tree: ast.AST) -> list[Function]:
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _calls(node: ast.AST) -> list[ast.Call]:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call)]


def _loads_target(function: Function) -> bool:
    """A primary-key fetch, or the branch-aware fetch that follows a working copy."""
    return any(
        (
            _call_name(call) == "get"
            and isinstance(call.func, ast.Attribute)
            and call.args
            and isinstance(call.args[0], ast.Name)
            and call.args[0].id in _TARGET_MODELS
        )
        or (
            _call_name(call) == "visible_scoped_row_or_none"
            and len(call.args) > 1
            and isinstance(call.args[1], ast.Name)
            and call.args[1].id in _TARGET_MODELS
        )
        for call in _calls(function)
    )


def _registered_write(function: Function) -> bool:
    return any(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in _WRITE_METHODS
        for decorator in function.decorator_list
    )


def _requires_write(function: Function) -> bool:
    return any(
        _call_name(call) == "verify_project_capability"
        and any(
            isinstance(arg, ast.Constant) and arg.value == _WRITE_CAPABILITY for arg in call.args
        )
        for call in _calls(function)
    )


def _closure(seed: set[str], calls: dict[str, set[str]]) -> set[str]:
    """``seed`` plus every function that calls into it, transitively."""
    names = set(seed)
    while True:
        grown = names | {name for name, called in calls.items() if called & names}
        if grown == names:
            return names
        names = grown


def _target_write_sites(functions: list[tuple[str, Function]]) -> set[tuple[str, str]]:
    by_module: dict[str, dict[str, Function]] = {}
    for rel, function in functions:
        by_module.setdefault(rel, {})[function.name] = function
    sites = set()
    for rel, module in by_module.items():
        local = {
            name: {n for c in _calls(fn) if (n := _call_name(c))} & set(module)
            for name, fn in module.items()
        }
        loaders = _closure({name for name, fn in module.items() if _loads_target(fn)}, local)
        writers = _closure({name for name, fn in module.items() if _requires_write(fn)}, local)
        reachable = {
            name for name, fn in module.items() if _registered_write(fn) and name in writers
        }
        pending = list(reachable)
        while pending:
            for name in local[pending.pop()] - reachable:
                reachable.add(name)
                pending.append(name)
        sites.update((rel, name) for name in reachable & writers & loaders)
    return sites


def _ungated(functions: list[tuple[str, Function]], calls: dict[str, set[str]]) -> list[str]:
    gates = _closure({_GATE}, calls)
    sites = _target_write_sites(functions)
    out: list[str] = []
    for rel, function in functions:
        if (rel, function.name) not in sites:
            continue
        gate_lines = [c.lineno for c in _calls(function) if _call_name(c) in gates]
        commit_lines = [c.lineno for c in _calls(function) if _call_name(c) == "commit"]
        if not gate_lines or (commit_lines and min(commit_lines) < min(gate_lines)):
            out.append(f"{rel}::{function.name}")
    return out


def _parsed() -> tuple[list[tuple[str, Function]], dict[str, set[str]]]:
    in_scope: list[tuple[str, Function]] = []
    calls: dict[str, set[str]] = {}
    for path in _production_python_files():
        if _BACKEND / "api" not in path.parents:
            continue
        rel = str(path.relative_to(_REPO_ROOT))
        for function in _functions(ast.parse(path.read_text())):
            calls.setdefault(function.name, set()).update(
                name for call in _calls(function) if (name := _call_name(call))
            )
            if _SCOPE in path.parents:
                in_scope.append((rel, function))
    return in_scope, calls


def test_every_ontology_write_that_loads_a_target_runs_the_read_gate() -> None:
    functions, calls = _parsed()
    sites = [site for site in _ungated(functions, calls) if site not in WRITE_TARGET_EXEMPT]
    assert not sites, (
        f"These write routes load an entity or relationship by id without reaching "
        f"{_GATE} before their first commit: {sites}. Call it on the loaded record "
        "with the route's missing-record detail, or add the route to "
        "WRITE_TARGET_EXEMPT with the reason it is safe."
    )


def test_the_population_includes_the_known_target_writes() -> None:
    """Guards against a scan that silently matches nothing."""
    functions, _calls_by_name = _parsed()
    population = {name for _, name in _target_write_sites(functions)}
    assert {
        "update_entity_profile",
        "propose_entity_profile_fact",
        "insert_entity_timeseries_observations",
        "update_relationship_valid_interval",
    } <= population, population


def test_write_target_exemptions_are_live_and_reasoned() -> None:
    functions, calls = _parsed()
    ungated = set(_ungated(functions, calls))
    stale = sorted(site for site in WRITE_TARGET_EXEMPT if site not in ungated)
    assert not stale, f"These exemptions now reach the gate: {stale}"
    for site, reason in WRITE_TARGET_EXEMPT.items():
        assert len(reason.split()) >= 8, f"{site}: the reason is too thin to review"


_ROUTE = (
    "@router.patch('/x/{i}')\ndef f(i, session):\n"
    "    verify_project_capability(session, p, user, 'ontology.data.write')\n"
)


@pytest.mark.parametrize(
    ("source", "flagged"),
    [
        (_ROUTE + "    e = session.get(Entity, i)\n    e.name = 'x'\n    session.commit()\n", True),
        (
            _ROUTE + "    e = session.get(Entity, i)\n"
            "    enforce_object_operation(session, e, operation='read')\n"
            "    session.commit()\n",
            True,
        ),
        (
            _ROUTE + "    e = session.get(Entity, i)\n"
            "    enforce_object_operation(session, e, operation=selected)\n"
            "    session.commit()\n",
            True,
        ),
        (
            _ROUTE
            + "    e = session.get(Entity, i)\n"
            "    enforce_object_operation(session, e, operation='write')\n"
            "    session.commit()\n",
            False,
        ),
        (
            _ROUTE + "    e = session.get(EntityRelationship, i)\n    session.commit()\n"
            "    enforce_object_operation(session, e, operation='write')\n",
            True,
        ),
        (
            "def load(session, i):\n    e = session.get(Entity, i)\n"
            "    enforce_object_operation(session, e, operation='write')\n    return e\n"
            + _ROUTE
            + "    e = load(session, i)\n    session.commit()\n",
            False,
        ),
        (
            "def load(session, i):\n    return session.get(Entity, i)\n"
            + _ROUTE
            + "    load(session, i)\n    session.commit()\n",
            True,
        ),
        (
            "@router.patch('/x/{i}')\ndef f(i, session):\n    return write(session, i)\n"
            "def write(session, i):\n"
            "    verify_project_capability(session, p, user, 'ontology.data.write')\n"
            "    e = session.get(Entity, i)\n    session.commit()\n",
            True,
        ),
        (
            "@router.patch('/x/{i}')\ndef f(i, session):\n    return write(session, i)\n"
            "def write(session, i):\n"
            "    verify_project_capability(session, p, user, 'ontology.data.write')\n"
            "    e = session.get(Entity, i)\n"
            "    enforce_object_operation(session, e, operation='write')\n"
            "    session.commit()\n",
            False,
        ),
        (
            "@router.patch('/x/{i}')\ndef f(i, session):\n    return write(session, i)\n"
            "def write(session, i):\n"
            "    verify_project_capability(session, p, user, 'ontology.data.write')\n"
            "    e = session.get(Entity, i)\n    session.commit()\n"
            "    enforce_object_operation(session, e, operation='write')\n",
            True,
        ),
        ("@router.get('/x/{i}')\ndef f(i, session):\n    return session.get(Entity, i)\n", False),
        (
            "@router.post('/x')\ndef f(i, session):\n"
            "    verify_project_capability(session, p, user, 'ontology.data.read')\n"
            "    return session.get(Entity, i)\n",
            False,
        ),
    ],
)
def test_write_target_detection(source: str, flagged: bool) -> None:
    tree = ast.parse(source)
    functions = [("m.py", fn) for fn in _functions(tree)]
    calls = {fn.name: {n for c in _calls(fn) if (n := _call_name(c))} for _, fn in functions}
    assert bool(_ungated(functions, calls)) is flagged
