"""Generated Python clients send no JSON body when an optional body is omitted.

openapi-python-client 0.29.1 serialized the ``Unset`` sentinel for optional
bodies of union type and raised ``TypeError`` before any request was sent, so
``query_entities`` (the ordinary entity query) failed for every caller that
did not pass a related-entity selection. ``sdks/generated/python-templates``
overrides the body macro; these tests hold the regenerated clients to it.
"""

import importlib
import inspect
import pkgutil
import sys
import uuid
from pathlib import Path

import pytest

from backend.tests.api.ontology.test_ontology_entity_query import _seed_players

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

GENERATED = Path(__file__).resolve().parents[4] / "sdks" / "generated" / "python"


@pytest.fixture
def generated():
    sys.path.insert(0, str(GENERATED))
    try:
        yield
    finally:
        sys.path.remove(GENERATED.as_posix())
        for name in [m for m in sys.modules if m.startswith("lodge_api_client")]:
            del sys.modules[name]


def _optional_body_endpoints():
    """Every generated endpoint whose ``body`` parameter defaults to ``UNSET``."""
    import lodge_api_client.api as api
    from lodge_api_client.types import Unset

    found = []
    for info in pkgutil.walk_packages(api.__path__, prefix="lodge_api_client.api."):
        module = importlib.import_module(info.name)
        get_kwargs = getattr(module, "_get_kwargs", None)
        if get_kwargs is None:
            continue
        body = inspect.signature(get_kwargs).parameters.get("body")
        if body is not None and isinstance(body.default, Unset):
            found.append(module)
    return found


def _required_arguments(get_kwargs):
    return {
        name: uuid.uuid4() if "UUID" in str(parameter.annotation) else "x"
        for name, parameter in inspect.signature(get_kwargs).parameters.items()
        if parameter.default is inspect.Parameter.empty
    }


def test_every_omitted_optional_body_sends_no_json(generated):
    endpoints = _optional_body_endpoints()

    assert endpoints, "the generated client has endpoints with optional bodies"
    for module in endpoints:
        kwargs = module._get_kwargs(**_required_arguments(module._get_kwargs))
        assert "json" not in kwargs, module.__name__


def test_generated_query_entities_without_a_body_reads_entities(
    generated, admin_client, db_session, project
):
    _seed_players(db_session, project)
    db_session.commit()

    from lodge_api_client import Client
    from lodge_api_client.api.ontology.query_entities import sync_detailed

    client = Client(base_url="http://testserver").set_httpx_client(admin_client)

    response = sync_detailed(client=client, project_id=project.id, limit=10)

    assert response.status_code == 200, response.content
    assert response.parsed.items, "the seeded entities are returned"
