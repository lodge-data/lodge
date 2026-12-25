"""The generated Python client resolves a merged-away identifier through the real route."""

import sys
from pathlib import Path

import pytest

from backend.tests.api.misc.identifier_resolve_helpers import NAMESPACE, _bob_jones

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


def test_generated_python_client_resolves_a_merged_away_identifier(
    generated, admin_client, db_session, project
):
    survivor, first, second = _bob_jones(db_session, project)

    from lodge_api_client import Client
    from lodge_api_client.api.ontology.resolve_identifiers import sync_detailed
    from lodge_api_client.models.identifier_match_matched_via import IdentifierMatchMatchedVia
    from lodge_api_client.models.identifier_resolve_item_status import IdentifierResolveItemStatus
    from lodge_api_client.models.identifier_resolve_request import IdentifierResolveRequest

    body = IdentifierResolveRequest(
        namespace=NAMESPACE, values=["103361", "999"], entity_type="team"
    )
    client = Client(base_url="http://testserver").set_httpx_client(admin_client)

    response = sync_detailed(client=client, body=body, project_id=project.id)

    assert response.status_code == 200, response.content
    parsed = response.parsed
    assert parsed.namespace == NAMESPACE
    orphan, missing = parsed.items
    assert orphan.status == IdentifierResolveItemStatus.RESOLVED
    (match,) = orphan.matches
    assert match.entity_id == survivor.id
    assert match.matched_via == IdentifierMatchMatchedVia.MERGED_MEMBER
    assert sorted(match.merged_member_ids, key=str) == sorted([first.id, second.id], key=str)
    assert missing.status == IdentifierResolveItemStatus.UNRESOLVED
    assert missing.matches == []
