from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.modules.asset_graph.assets import entities as entities_module
from backend.modules.asset_graph.assets.entities import register_entities_asset
from backend.modules.asset_graph.core.registry import _clear_registry
from backend.tests.unit.asset_entities.helpers import CapturingResolver, CtxYielder


@pytest.fixture(autouse=True)
def _ensure_registered(monkeypatch):
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda session: True
    )
    _clear_registry()
    register_entities_asset()
    yield
    _clear_registry()
    entities_module._resolve_fn = None
    entities_module._session_factory_override = None


@pytest.fixture
def fake_resolver():
    resolver = CapturingResolver()
    entities_module._resolve_fn = resolver
    yield resolver
    entities_module._resolve_fn = None


@pytest.fixture
def fake_session_factory(db_session: Session):
    class _Adapter:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self):
            self.calls += 1
            return CtxYielder(db_session)

    adapter = _Adapter()
    entities_module._session_factory_override = adapter
    yield adapter
    entities_module._session_factory_override = None
