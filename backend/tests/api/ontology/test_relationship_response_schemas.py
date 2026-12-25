"""The relationship response schemas must describe what the code returns.

Both relationship reads hand back bare dicts and are documented through
``responses={200: {"model": ...}}``, which puts the schema into OpenAPI
without FastAPI validating the payload against it. That is deliberate --
``response_model`` would filter live responses down to declared fields --
but it means nothing at runtime notices when the two drift apart.

This is that notice. It is downstream of the real handlers rather than a
restatement of the models: it calls the endpoints, then checks the actual
keys against the declared fields. A field added to a serializer and not to
its model fails here, which is the drift that left App Workspace guessing
at the row shape in the first place.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology.relationship_schemas import (
    EntityRelationshipRow,
    EntityRelationshipsResponse,
    RelationshipRow,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _coach_and_team(db_session: Session, project: Project) -> tuple[Entity, Entity]:
    """A person coaching a team: the traversal shape app code actually needs."""
    coach = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Pat Rivers",
        mention_count=1,
    )
    team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="basketball_team",
        canonical_name="Rice University",
        mention_count=1,
    )
    db_session.add(coach)
    db_session.add(team)
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=coach.id,
            to_entity_id=team.id,
            relationship_type="coaches_team",
            properties={"season_end_year": 2024},
        )
    )
    db_session.commit()
    return coach, team


def test_entity_relationships_response_declares_every_key_the_handler_returns(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    coach, _team = _coach_and_team(db_session, project)

    response = admin_client.get(
        f"/api/ontology/entities/{coach.id}/relationships?project_id={project.id}"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    top_level = set(body) - set(EntityRelationshipsResponse.model_fields)
    assert not top_level, f"undeclared top-level keys: {sorted(top_level)}"

    row = body["relationships"][0]
    undeclared = set(row) - set(EntityRelationshipRow.model_fields)
    assert not undeclared, (
        "the handler returns keys the schema does not declare, so generated "
        f"clients cannot see them: {sorted(undeclared)}"
    )

    # And the declared types actually accept the payload.
    EntityRelationshipsResponse.model_validate(body)


def test_list_relationships_response_declares_every_key_the_handler_returns(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _coach_and_team(db_session, project)

    response = admin_client.get(f"/api/ontology/relationships?project_id={project.id}")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert rows, "expected the seeded relationship"

    undeclared = set(rows[0]) - set(RelationshipRow.model_fields)
    assert not undeclared, f"undeclared keys: {sorted(undeclared)}"
    RelationshipRow.model_validate(rows[0])


def test_documented_traversal_recipe_finds_the_related_entity(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The recipe in entity_id's description must actually work.

    App code filtering on row.entity_type is the bug that started this:
    it is conditional, and when absent the filter yields nothing, which is
    indistinguishable from "this coach has no team". Matching on the
    endpoint briefs works on every row.
    """
    coach, team = _coach_and_team(db_session, project)

    rows = admin_client.get(
        f"/api/ontology/entities/{coach.id}/relationships?project_id={project.id}"
    ).json()["relationships"]

    found = [
        endpoint
        for row in rows
        for endpoint in (row.get("from_entity"), row.get("to_entity"))
        if endpoint and endpoint["entity_type"] == "basketball_team"
    ]
    assert [endpoint["id"] for endpoint in found] == [str(team.id)]


def test_merged_endpoint_row_reports_the_canonical_projection(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """Merges are resolved before the endpoints are compared.

    Worth pinning because the obvious guess is the opposite one, and I
    made it: querying by a merged-away id looks like it should defeat the
    far-endpoint projection, since the row's endpoints are canonical ids
    that the id you passed matches neither of. It does not.
    canonical_entity_id_for_member resolves the member to its canonical
    entity first, so direction / entity_id / entity_type are all emitted
    and describe the canonical view.

    The field descriptions say exactly this, so this test is what keeps
    them from being a confident guess. It also pins the consequence that
    matters for app code: comparing your own id against
    from_entity_id / to_entity_id is what breaks under a merge, not the
    projection.
    """
    canonical, team = _coach_and_team(db_session, project)
    merged = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="P. Rivers",
        mention_count=1,
    )
    db_session.add(merged)
    db_session.flush()

    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add_all(
        [
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=merged.id,
                membership_status="merged",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=canonical.id,
                membership_status="active",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=team.id,
                member_entity_id=team.id,
                membership_status="active",
            ),
        ]
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()

    body = admin_client.get(
        f"/api/ontology/entities/{merged.id}/relationships?project_id={project.id}"
    ).json()
    rows = body["relationships"]
    assert rows, "the merged-away id must still resolve its canonical edges"

    row = rows[0]
    # The projection survives the merge and speaks in canonical terms.
    assert row["direction"] == "outgoing"
    assert row["entity_type"] == "basketball_team"
    assert row["entity_id"] == str(team.id)
    # And the id we queried with matches NEITHER endpoint, which is why
    # endpoint-id comparison is the wrong way to find the far end.
    assert str(merged.id) not in (row["from_entity_id"], row["to_entity_id"])
    assert row["from_entity_id"] == str(canonical.id)

    # Whatever the projection does here, the schema must still describe it.
    for row in rows:
        undeclared = set(row) - set(EntityRelationshipRow.model_fields)
        assert not undeclared, f"undeclared on a merged row: {sorted(undeclared)}"
    EntityRelationshipsResponse.model_validate(body)

    # And the documented recipe still reaches the team, whether or not the
    # convenience projection survived the merge.
    found = [
        endpoint
        for row in rows
        for endpoint in (row.get("from_entity"), row.get("to_entity"))
        if endpoint and endpoint["entity_type"] == "basketball_team"
    ]
    assert [endpoint["id"] for endpoint in found] == [str(team.id)]
