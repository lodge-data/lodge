"""Every by-id entity read resolves the id through the identity resolver (G1).

An entity id Lodge issued keeps answering: as the entity, as its survivor after a
merge, or as a tombstone after a delete. That holds for a caller in another project
of the tenant too, so a read that looks an id up with ``session.get(Entity, ...)``
would answer a merged-away id with a stale record and a deleted id with a bare 404.

This scan finds every GET route that takes ``{entity_id}`` in its path and requires
its handler to read through one of the resolver entry points in ``ENTRY_POINTS``,
or to appear in ``EXEMPT`` with the reason it does not need to. It then checks the
chain from each entry point down to ``resolve_entity_refs``, and that the agent
tools' by-id reads reach it too, so an entry point cannot stay in the list after
it stopped resolving.

What it covers: GET routes under ``backend/api`` with ``{entity_id}`` in the path, and
POST routes whose request body model declares entity ids (``entity_ids`` or
``start_entity_ids``). Body-id routes must read through ``batch_ref_entries``, which
answers a ``refs`` entry for every requested id, or appear in ``BODY_EXEMPT``.
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

BACKEND = Path(__file__).resolve().parents[3]
ROOT = BACKEND.parent

#: Functions a handler may read through. Each is checked to reach the resolver.
ENTRY_POINTS = {
    "read_entity_ref",
    "read_history_targets",
    "readable_entity",
    "entity_for_get",
    "answer_refs",
    "batch_ref_entries",
    "resolve_selected_ids",
}

#: Each entry point and the function it must call, down to the resolver itself.
CHAIN = {
    "read_entity_ref": "entity_for_get",
    "readable_entity": "entity_for_get",
    "read_history_targets": "raise_if_deleted",
    "entity_for_get": "_single_answer",
    "raise_if_deleted": "_single_answer",
    "_single_answer": "answer_refs",
    "batch_ref_entries": "answer_refs",
    "resolve_selected_ids": "answer_refs",
    "answer_refs": "resolve_entity_refs",
    "agent_answers": "answer_refs",
}

#: Routes that do not need the generic entry point, with the reason.
EXEMPT: dict[str, str] = {
    "backend/api/network/site_model_beliefs.py:get_site_model_entity_spatial_belief": (
        "reads one site model's derived beliefs and resolves the id through that model's own "
        "identity fold (_visible_site_model_entity), then reads only the model's project"
    ),
}

#: Body-id POST routes that may skip the resolver, with the reason. None does today: every
#: route that selects by body ids resolves them in one ``batch_ref_entries`` or
#: ``resolve_selected_ids`` call. A route listed here needs a reason a reviewer accepts.
BODY_EXEMPT: dict[str, str] = {}
_BODY_ID_FIELDS = {"entity_ids", "start_entity_ids"}

#: By-id reads in the agent tools: file -> function that must reach the resolver.
AGENT_READS = {
    "backend/core/agent/ontology_query_refs.py": "read_entity_refs",
    "backend/core/agent/network_traversal/refs.py": "resolve_request_ids",
}
AGENT_CALLERS = {
    "backend/core/agent/ontology_query_tool.py": "read_entity_refs",
    "backend/core/agent/network_traversal/tool.py": "resolve_request_ids",
}


def _names(node: ast.AST) -> set[str]:
    found: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            found.add(child.id)
        elif isinstance(child, ast.Attribute):
            found.add(child.attr)
    return found


def _route_path(function: ast.AST) -> str | None:
    assert isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
    for decorator in function.decorator_list:
        if (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr == "get"
            and decorator.args
            and isinstance(decorator.args[0], ast.Constant)
            and isinstance(decorator.args[0].value, str)
        ):
            return decorator.args[0].value
    return None


@functools.lru_cache(maxsize=1)
def _functions() -> dict[str, list[tuple[str, ast.AST]]]:
    """Every function in backend/api and backend/core/agent by name, with its file."""

    found: dict[str, list[tuple[str, ast.AST]]] = {}
    for base in ("api", "core/agent", "modules/ontology"):
        for path in sorted((BACKEND / base).rglob("*.py")):
            relative = path.relative_to(ROOT).as_posix()
            tree = ast.parse(path.read_text(), filename=relative)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    found.setdefault(node.name, []).append((relative, node))
    return found


def _by_id_get_routes() -> dict[str, ast.AST]:
    routes: dict[str, ast.AST] = {}
    for path in sorted((BACKEND / "api").rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(), filename=relative)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            route = _route_path(node)
            if route is not None and "{entity_id}" in route:
                routes[f"{relative}:{node.name}"] = node
    return routes


def _body_id_post_routes() -> dict[str, ast.AST]:
    """POST handlers whose body model declares entity id fields."""

    models: set[str] = set()
    trees = []
    for path in sorted((BACKEND / "api").rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(), filename=relative)
        trees.append((relative, tree))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if (
                        isinstance(item, ast.AnnAssign)
                        and isinstance(item.target, ast.Name)
                        and item.target.id in _BODY_ID_FIELDS
                    ):
                        models.add(node.name)
    routes: dict[str, ast.AST] = {}
    for relative, tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            posts = any(
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute)
                and d.func.attr == "post"
                for d in node.decorator_list
            )
            annotations = {
                ast.unparse(a.annotation)
                for a in [*node.args.args, *node.args.kwonlyargs]
                if a.annotation is not None
            }
            if posts and any(m in annotation for m in models for annotation in annotations):
                routes[f"{relative}:{node.name}"] = node
    return routes


def test_every_body_id_read_resolves_its_ids() -> None:
    routes = _body_id_post_routes()
    assert {
        "backend/api/ontology/entity_query.py:batch_entities",
        "backend/api/ontology/entity_batch.py:batch_entity_timeseries_snapshot",
        "backend/api/ontology/entity_relationships_batch.py:batch_entity_relationships",
        "backend/api/network/geo_tracks.py:post_geo_tracks",
        "backend/api/network/geo_object_states.py:post_geo_object_states",
        "backend/api/network/geo_object_state_history.py:post_geo_object_state_history",
        "backend/api/ontology/entity_query.py:page_entities",
        "backend/api/ontology/relationship_traverse.py:traverse_relationships",
    } <= set(routes)
    unresolved = sorted(
        key
        for key, function in routes.items()
        if key not in BODY_EXEMPT and not _reaches_entry_point(key, function)
    )
    assert not unresolved, (
        "These POST routes take entity ids in the body but do not resolve them, so a merged-away "
        "id selects nothing and a deleted id reports nothing. Resolve them with "
        "batch_ref_entries (backend/api/ontology/entity_ref_reads.py) and return its refs, or add "
        f"the route to BODY_EXEMPT with what it does instead: {unresolved}"
    )
    assert set(BODY_EXEMPT) <= set(routes), "BODY_EXEMPT lists a route that no longer exists"
    assert all(BODY_EXEMPT.values())
    for key in BODY_EXEMPT:
        assert not (_names(routes[key]) & ENTRY_POINTS), f"{key} resolves now; drop the exemption"


def test_the_scan_sees_the_known_by_id_reads() -> None:
    names = {key.split(":")[1] for key in _by_id_get_routes()}
    assert {
        "get_entity",
        "get_entity_relationships",
        "get_entity_timeseries",
        "list_entity_timeseries_properties",
        "get_entity_timeline",
        "entity_lifecycle",
        "entity_operations",
        "get_entity_property_provenance",
        "get_entity_property_sources",
        "get_entity_detail",
        "get_neighbors",
        "get_entity_brief",
        "get_entity_timeseries_snapshot",
    } <= names


@functools.lru_cache(maxsize=None)
def _imported_modules(module: str) -> dict[str, str]:
    """Modules a file imports whole, by the name it calls them."""

    return {
        alias.asname or alias.name: f"{node.module.replace('.', '/')}/{alias.name}.py"
        for node in ast.walk(ast.parse((ROOT / module).read_text()))
        if isinstance(node, ast.ImportFrom) and node.module
        for alias in node.names
        if (ROOT / f"{node.module.replace('.', '/')}/{alias.name}.py").is_file()
    }


def _reaches_entry_point(key: str, function: ast.AST) -> bool:
    """Whether the handler reads through an entry point: directly, or by calling helpers
    of its own module or of a module it imports whole."""

    pending = [(key.split(":")[0], function)]
    seen: set[int] = set()
    while pending:
        module, node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if _names(node) & ENTRY_POINTS:
            return True
        imported = _imported_modules(module)
        calls = {(module, name) for name in _names(node)} | {
            (imported[child.value.id], child.attr)
            for child in ast.walk(node)
            if isinstance(child, ast.Attribute)
            and isinstance(child.value, ast.Name)
            and child.value.id in imported
        }
        pending += [
            (path, helper)
            for path, name in calls
            for found, helper in _functions().get(name, [])
            if found == path
        ]
    return False


def test_every_by_id_entity_read_goes_through_the_resolver() -> None:
    unresolved = {
        key: sorted(_names(function) & {"Entity"})
        for key, function in _by_id_get_routes().items()
        if key not in EXEMPT and not _reaches_entry_point(key, function)
    }
    assert not unresolved, (
        "These GET routes take {entity_id} but read it without the identity resolver, so a "
        "merged-away id answers a stale record and a deleted id a bare 404. Read through "
        "read_entity_ref (backend/api/ontology/entity_ref_reads.py), or add the route to "
        f"EXEMPT with the reason it cannot need one: {sorted(unresolved)}"
    )


def test_no_by_id_route_looks_the_entity_up_directly() -> None:
    direct: list[str] = []
    for key, function in _by_id_get_routes().items():
        if key in EXEMPT:
            continue
        for node in ast.walk(function):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == "Entity"
            ):
                direct.append(f"{key}:{node.lineno}")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "visible_scoped_row_or_none"
            ):
                direct.append(f"{key}:{node.lineno}")
    assert not direct, f"by-id routes must not fetch Entity rows themselves: {direct}"


def test_the_exemptions_are_current() -> None:
    routes = _by_id_get_routes()
    assert set(EXEMPT) <= set(routes), "EXEMPT lists a route that no longer exists"
    assert all(EXEMPT.values())
    for key in EXEMPT:
        assert not _reaches_entry_point(key, routes[key]), f"{key} resolves now; drop the exemption"


def test_each_entry_point_reaches_the_resolver() -> None:
    functions = _functions()
    for caller, callee in CHAIN.items():
        definitions = functions.get(caller)
        assert definitions, f"{caller} is gone; update CHAIN"
        assert any(callee in _names(node) for _, node in definitions), (
            f"{caller} no longer calls {callee}, so the by-id reads built on it stop resolving"
        )
    assert {"resolve_entity_refs"} <= set(functions)


def test_the_agent_tools_resolve_ids_before_reading_them() -> None:
    functions = _functions()
    for relative, function in AGENT_READS.items():
        nodes = [node for path, node in functions.get(function, []) if path == relative]
        assert nodes, f"{relative} no longer defines {function}"
        assert "agent_answers" in _names(nodes[0]), f"{function} must resolve through agent_answers"
    for relative, function in AGENT_CALLERS.items():
        tree = ast.parse((ROOT / relative).read_text(), filename=relative)
        assert function in _names(tree), f"{relative} no longer calls {function}"
