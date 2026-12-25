"""Bundled tabular relationships are walked like stored ones.

The shared fixture seeds ``source -plays-> target`` (a stored row that a bundle also
observes), ``source -plays-> other`` (bundle observations only) and
``target -knows-> other`` (a stored row).
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.integration.network.network_bundled_fixtures import _seed
from backend.tests.integration.ontology.relationship_traverse_support import traverse

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def world(db_session: Session, project: Project) -> dict[str, uuid.UUID]:
    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, None)
    return {
        "source": source.id,
        "target": target.id,
        "other": other.id,
        "overlap": overlap.id,
        "physical": physical.id,
        "bundled": bundled_id,
    }


def test_bundled_edges_are_walked_out_and_in(
    admin_client: TestClient, project: Project, world: dict[str, uuid.UUID]
) -> None:
    out = traverse(
        admin_client,
        project,
        [world["source"]],
        relationship_types=["plays", "knows"],
        max_depth=3,
    ).json()
    inbound = traverse(
        admin_client,
        project,
        [world["other"]],
        relationship_types=["plays", "knows"],
        direction="in",
        max_depth=1,
    ).json()

    assert {edge["id"]: edge["depth"] for edge in out["edges"]} == {
        str(world["overlap"]): 1,
        str(world["bundled"]): 1,
        str(world["physical"]): 2,
    }
    assert {edge["id"] for edge in inbound["edges"]} == {
        str(world["bundled"]),
        str(world["physical"]),
    }


def test_bundled_edges_honour_the_type_allowlist(
    admin_client: TestClient, project: Project, world: dict[str, uuid.UUID]
) -> None:
    plays = traverse(
        admin_client, project, [world["source"]], relationship_types=["plays"], max_depth=3
    ).json()
    unrelated = traverse(
        admin_client, project, [world["source"]], relationship_types=["knows"]
    ).json()

    assert {edge["id"] for edge in plays["edges"]} == {
        str(world["overlap"]),
        str(world["bundled"]),
    }
    assert unrelated["edges"] == []


def test_bundled_edges_honour_valid_time(
    admin_client: TestClient, project: Project, world: dict[str, uuid.UUID]
) -> None:
    before_bundles = traverse(
        admin_client,
        project,
        [world["source"]],
        relationship_types=["plays"],
        valid_at="2025-06-01T00:00:00Z",
    ).json()
    inside = traverse(
        admin_client,
        project,
        [world["source"]],
        relationship_types=["plays"],
        valid_at="2026-01-15T00:00:00Z",
    ).json()

    assert {edge["id"] for edge in before_bundles["edges"]} == {str(world["overlap"])}
    assert {edge["id"] for edge in inside["edges"]} == {
        str(world["overlap"]),
        str(world["bundled"]),
    }
