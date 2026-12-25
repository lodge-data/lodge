"""Ontology admin/API route handlers must be sync (threadpool) functions.

Every handler on these routers opens a synchronous database session. An
``async def`` handler runs those queries directly on the event loop and
stalls every other request behind them, which is exactly how the
completeness endpoint froze the whole admin dashboard, and how one
multi-minute merge accept in ``backend.api.admin_entity`` stalled every
other request on its API worker. This regression test pins the sync-def
conversion: no route handler in ``backend.api.admin_ontology``,
``backend.api.admin_entity`` or ``backend.api.ontology.entities`` may be a
coroutine function, except the handlers named in ``_AWAITING_HANDLERS``.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from collections.abc import Iterator

from fastapi import APIRouter
from fastapi.routing import APIRoute

import backend.api.admin_entity as admin_entity_pkg
import backend.api.admin_ontology as admin_ontology_pkg

# Handlers that await real async work, each with what it awaits.
_AWAITING_HANDLERS = {
    "propose_refinement": "awaits the model call that drafts the proposal",
}


def _target_modules() -> Iterator[object]:
    yield importlib.import_module("backend.api.ontology.entities")
    for package in (admin_ontology_pkg, admin_entity_pkg):
        yield package
        for module_info in pkgutil.walk_packages(
            package.__path__,
            prefix=f"{package.__name__}.",
        ):
            yield importlib.import_module(module_info.name)


def _iter_routes() -> Iterator[tuple[str, APIRoute]]:
    for module in _target_modules():
        for value in vars(module).values():
            if not isinstance(value, APIRouter):
                continue
            for route in value.routes:
                if isinstance(route, APIRoute):
                    yield module.__name__, route


def test_no_route_handler_is_a_coroutine_function() -> None:
    seen: set[tuple[str, tuple[str, ...]]] = set()
    offenders: list[str] = []
    for module_name, route in _iter_routes():
        key = (route.path, tuple(sorted(route.methods or ())))
        if key in seen:
            # Sub-routers are re-exported through parent routers; each
            # handler only needs to be checked once.
            continue
        seen.add(key)
        endpoint = inspect.unwrap(route.endpoint)
        if endpoint.__name__ in _AWAITING_HANDLERS:
            continue
        if inspect.iscoroutinefunction(endpoint):
            offenders.append(f"{module_name}: {sorted(route.methods or ())} {route.path}")
    assert seen, "expected to discover ontology route handlers"
    assert not offenders, (
        "async def route handlers found on sync-session routers "
        "(they block the event loop):\n" + "\n".join(offenders)
    )
