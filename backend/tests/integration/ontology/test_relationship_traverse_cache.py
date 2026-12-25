"""A traversal is stored only where its bytes are the same for everyone, until its inputs move."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.api.ontology import relationship_traverse
from backend.config import settings
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.read_cache.fence import read_fence
from backend.modules.ontology.read_cache.identity import gzip_etag
from backend.tests.integration.ontology.relationship_traverse_support import (
    add_edge,
    add_entity,
    build_chain,
    edge_ids,
    traverse,
)
from backend.tests.support.guest_access import define_dimension, restrict_record
from backend.tests.support.protected_values import protect_property
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def computations(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """One entry per time the route walked the graph rather than served bytes."""

    from backend.api.ontology import relationship_traverse_compute

    calls: list[str] = []
    original = relationship_traverse_compute.traverse

    def counted(*args: Any, **kwargs: Any):
        calls.append("traverse")
        return original(*args, **kwargs)

    monkeypatch.setattr(relationship_traverse_compute, "traverse", counted)
    return calls


def _lineage(db_session: Session, project: Project):
    entities, edges = build_chain(db_session, project, ["A", "B", "C"])
    commit_boundary(db_session)
    return entities, edges


def test_a_repeated_traversal_is_served_from_stored_bytes_identical_to_the_first(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    entities, _ = _lineage(db_session, project)

    first = traverse(admin_client, project, [entities[0]], max_depth=4)
    second = traverse(admin_client, project, [entities[0]], max_depth=4)

    assert first.status_code == second.status_code == 200
    assert computations == ["traverse"]
    assert second.content == first.content
    assert second.headers["etag"] == gzip_etag(first.headers["etag"])
    assert first.headers["cache-control"] == "private, no-cache"


def test_stored_bytes_are_the_bytes_the_route_returns_without_the_cache(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entities, _ = _lineage(db_session, project)
    cached = traverse(admin_client, project, [entities[0]], view="full")
    monkeypatch.setattr(settings, "read_cache_enabled", False)

    uncached = traverse(admin_client, project, [entities[0]], view="full")

    assert "etag" not in uncached.headers
    assert cached.content == uncached.content


def test_different_requests_do_not_share_an_entry_and_allowlist_order_does_not_matter(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    entities, _ = _lineage(db_session, project)

    shallow = traverse(admin_client, project, [entities[0]], max_depth=1)
    deep = traverse(admin_client, project, [entities[0]], max_depth=2)
    one = traverse(admin_client, project, [entities[0]], relationship_types=["mentored", "x"])
    other = traverse(admin_client, project, [entities[0]], relationship_types=["x", "mentored"])

    assert computations == ["traverse", "traverse", "traverse"]
    assert shallow.headers["etag"] != deep.headers["etag"]
    assert one.content == other.content


def test_a_new_relationship_is_visible_to_the_next_read(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    entities, _ = _lineage(db_session, project)
    before = traverse(admin_client, project, [entities[0]], max_depth=8).json()
    newcomer = add_entity(db_session, project, "D")
    new_edge = add_edge(db_session, project, entities[2], newcomer)
    db_session.commit()
    commit_boundary(db_session)

    after = traverse(admin_client, project, [entities[0]], max_depth=8).json()

    assert str(new_edge.id) not in edge_ids(before)
    assert str(new_edge.id) in edge_ids(after)
    assert computations == ["traverse", "traverse"]


def test_a_deleted_relationship_disappears_from_the_next_read(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, edges = _lineage(db_session, project)
    before = traverse(admin_client, project, [entities[0]], max_depth=8).json()
    db_session.delete(db_session.get(EntityRelationship, edges[1].id))
    db_session.commit()
    commit_boundary(db_session)

    after = traverse(admin_client, project, [entities[0]], max_depth=8).json()

    assert str(edges[1].id) in edge_ids(before)
    assert str(edges[1].id) not in edge_ids(after)


def test_hits_record_the_disclosure_a_computed_read_records(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entities, _ = _lineage(db_session, project)
    events: list[tuple[str, Any]] = []

    def disclose(session, request, project_id, user, asset_type, asset_id, details):
        events.append(("disclosure", (str(project_id), asset_type, details)))

    monkeypatch.setattr(relationship_traverse, "record_entity_content_disclosure", disclose)

    traverse(admin_client, project, [entities[0]])
    computed, events[:] = list(events), []
    traverse(admin_client, project, [entities[0]])

    assert computed and computed[0][0] == "disclosure"
    assert computed[0][1][1] == "ontology_relationships"
    assert events == computed


def _restrict(db_session: Session, project: Project, kind: str, target_id) -> None:
    keys = define_dimension(db_session, project, "traverse", ["staff"])
    restrict_record(
        db_session,
        keys,
        "entities" if kind == "entity" else "entity_relationships",
        target_id,
        "staff",
    )
    db_session.commit()
    commit_boundary(db_session)


def test_a_relationship_record_requirement_makes_the_traversal_caller_dependent(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    entities, edges = _lineage(db_session, project)
    fence_before = read_fence(
        db_session, project_id=project.id, entity_type=None, relationships=True
    )
    _restrict(db_session, project, "relationship", edges[1].id)

    first = traverse(admin_client, project, [entities[0]], max_depth=8)
    second = traverse(admin_client, project, [entities[0]], max_depth=8)

    fence = read_fence(db_session, project_id=project.id, entity_type=None, relationships=True)
    assert fence_before.invariant
    assert "record access" in fence.dependent_reasons
    assert computations == ["traverse", "traverse"]
    assert "etag" not in first.headers and "etag" not in second.headers


def test_a_relationship_restriction_invalidates_shared_entity_reads(
    db_session: Session, project: Project
) -> None:
    _, edges = _lineage(db_session, project)
    _restrict(db_session, project, "relationship", edges[0].id)

    fence = read_fence(db_session, project_id=project.id, entity_type=None)

    assert not fence.invariant
    assert "record access" in fence.dependent_reasons


def test_a_relationship_property_requirement_makes_the_traversal_caller_dependent(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    entities, edges = _lineage(db_session, project)
    relationship = db_session.get(EntityRelationship, edges[0].id)
    relationship.properties = {"secret": "withheld"}
    db_session.add(relationship)
    db_session.flush()
    keys = define_dimension(db_session, project, "traverse-property", ["staff"])
    protect_property(
        db_session, keys, relationship.id, "secret", "staff", kind=AssetKind.RELATIONSHIP
    )
    db_session.commit()
    commit_boundary(db_session)

    first = traverse(admin_client, project, [entities[0]])
    second = traverse(admin_client, project, [entities[0]])

    fence = read_fence(db_session, project_id=project.id, entity_type=None, relationships=True)
    assert "record access" in fence.dependent_reasons
    assert computations == ["traverse", "traverse"]
    assert "etag" not in first.headers and "etag" not in second.headers
    assert not read_fence(db_session, project_id=project.id, entity_type=None).invariant


def test_an_entity_requirement_makes_the_traversal_caller_dependent(
    admin_client: TestClient, db_session: Session, project: Project, computations: list[str]
) -> None:
    entities, _ = _lineage(db_session, project)
    _restrict(db_session, project, "entity", entities[2].id)

    first = traverse(admin_client, project, [entities[0]])
    second = traverse(admin_client, project, [entities[0]])

    assert computations == ["traverse", "traverse"]
    assert "etag" not in first.headers and "etag" not in second.headers


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE entity_relationships SET relationship_type = 'coached' WHERE project_id = :p",
        "DELETE FROM entity_relationships WHERE project_id = :p",
        "UPDATE tabular_ontology_mappings SET updated_at = now() WHERE project_id = :p",
        "DELETE FROM tabular_relationship_bundles WHERE project_id = :p",
        "DELETE FROM entity_tabular_contributions WHERE project_id = :p",
        "UPDATE ontology_projection_runs SET updated_at = now() WHERE project_id = :p",
    ],
)
def test_a_write_to_any_input_of_a_bundled_or_stored_relationship_moves_the_version(
    db_session: Session, project: Project, statement: str
) -> None:
    from backend.tests.integration.network.network_bundled_fixtures import _seed

    _seed(db_session, project, None)
    commit_boundary(db_session)
    before = read_fence(db_session, project_id=project.id, entity_type=None, relationships=True)

    result = db_session.execute(text(statement), {"p": project.id})

    after = read_fence(db_session, project_id=project.id, entity_type=None, relationships=True)
    assert result.rowcount > 0, "the fixture holds a row for every versioned input"
    assert after.data_version != before.data_version


def test_every_relationship_trigger_is_installed_and_the_fence_sees_them(
    db_session: Session, project: Project
) -> None:
    fence = read_fence(db_session, project_id=project.id, entity_type=None, relationships=True)

    assert fence.triggers_installed


@pytest.mark.parametrize("pending", ["hold", "classification"])
def test_first_pending_classification_cannot_reuse_preexisting_response_bytes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    computations: list[str],
    pending: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.tests.support.owner_privileges import schema_owner

    calls = []
    original = relationship_traverse.compute_traversal

    def computed(*args, **kwargs):
        calls.append("computed")
        return original(*args, **kwargs)

    monkeypatch.setattr(relationship_traverse, "compute_traversal", computed)
    entities, edges = _lineage(db_session, project)
    held_edge = edges[1].id
    first = traverse(admin_client, project, [entities[0]], max_depth=8)
    assert first.headers.get("etag")
    assert str(held_edge) in edge_ids(first.json())
    before = read_fence(db_session, project_id=project.id, entity_type=None, relationships=True)
    assert before.invariant
    with schema_owner(db_session):
        assert (
            db_session.scalar(
                text("SELECT count(*) FROM access_tuples WHERE project_id=:project"),
                {"project": project.id},
            )
            == 0
        )
        if pending == "hold":
            db_session.execute(
                text(
                    "INSERT INTO lodge_private.access_record_holds"
                    "(project_id,target_kind,target_id,source_kind) "
                    "VALUES (:project,'relationship',:edge,'maintenance')"
                ),
                {"project": project.id, "edge": held_edge},
            )
        else:
            db_session.execute(
                text(
                    "INSERT INTO access_rules(project_id,tenant_id,kind,name,definition) "
                    "VALUES (:project,:tenant,'classification','Pending classification', "
                    '\'{"kind":"classification"}\'::jsonb)'
                ),
                {"project": project.id, "tenant": project.tenant_id},
            )
    db_session.commit()
    commit_boundary(db_session)
    after = read_fence(db_session, project_id=project.id, entity_type=None, relationships=True)
    assert after.data_version == before.data_version
    second = traverse(admin_client, project, [entities[0]], max_depth=8)
    assert calls == ["computed", "computed"]
    assert "etag" not in second.headers
    # A held record is hidden. A rule still being applied hides nothing: readers
    # keep the last committed access (migration 0888), recomputed and never cached.
    assert (str(held_edge) in edge_ids(second.json())) is (pending == "classification")
    assert not after.invariant and "record access" in after.dependent_reasons
