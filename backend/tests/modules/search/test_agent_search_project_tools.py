"""A project tool linked to a result is not a record and must not fail the search."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.modules.assets.types import AssetKind
from backend.modules.search.agent_search.visibility import visible_keys


@pytest.mark.unit
@pytest.mark.parametrize("kind", [AssetKind.ONTOLOGY_STUDIO, AssetKind.MODEL_STUDIO])
def test_project_tools_are_left_out_without_a_record_check(kind: AssetKind) -> None:
    authz = SimpleNamespace(capabilities={"asset.read.metadata", "asset.read.content"})
    keys = {(kind.value, uuid.uuid4())}
    # No session: asking the database about a kind with no records is the failure.
    assert visible_keys(None, SimpleNamespace(id=uuid.uuid4()), None, authz, keys) == set()
