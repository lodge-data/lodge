"""Direct observations keep their source permissions after entity resolution."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from backend.models.knowledge.identity_resolution_constants import GRAPH_REVISION_ACTIVE
from backend.models.knowledge.identity_resolution_graph import EntityGraphRevision
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.modules.permissions import add_member
from backend.tests.api.ontology.test_ontology_entity_query import _seed_players
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_operation
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_merged_direct_source_is_readable_but_excluded_from_an_aggregate(
    user_client, db_session, project, normal_user
):
    players = _seed_players(db_session, project)
    owner, source = players["Ada"], players["Bea"]
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    for entity, month, value in ((owner, 1, 12), (source, 2, 37)):
        insert_entity_timeseries_observation(
            db_session,
            entity=entity,
            property_name="points",
            observed_at=datetime(2025, month, 1, tzinfo=UTC),
            value=value,
            value_type="number",
            evidence="test source",
            actor_id=project.owner_id,
        )
    revision = EntityGraphRevision(
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
    )
    db_session.add(revision)
    db_session.flush()
    with owner_role(db_session):
        db_session.execute(
            text("""INSERT INTO entity_graph_effective_memberships
            (id, tenant_id, revision_id, canonical_entity_id, member_entity_id,
             created_at, updated_at, membership_status)
            VALUES (gen_random_uuid(), :tenant, :revision, :owner, :source,
                    now(), now(), 'merged')"""),
            {
                "tenant": project.tenant_id,
                "revision": revision.id,
                "owner": owner.id,
                "source": source.id,
            },
        )
        db_session.execute(
            text("UPDATE projects SET active_entity_graph_revision_id=:revision WHERE id=:project"),
            {"revision": revision.id, "project": project.id},
        )
    keys = define_dimension(db_session, project, "aggregate_source", ["staff"])
    restrict_operation(
        db_session, keys, "entity", source.id, "aggregate", "staff", property_name="points"
    )
    db_session.commit()
    commit_boundary(db_session)
    body = {
        "entity_ids": [str(owner.id)],
        "as_of": "2025-12-31T00:00:00Z",
        "include_snapshot": True,
        "property_names": ["points"],
        "history_summary": {
            "start": "2025-01-01T00:00:00Z",
            "end": "2025-12-31T00:00:00Z",
            "anchor_property": "points",
            "timestamp_mode": "none",
        },
    }
    response = user_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json=body,
    )
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    points = next(value for value in item["values"] if value["property_name"] == "points")
    assert points["value"] == 37
    assert item["summaries"][0]["values"]["points"]["sum"] == 12
    path = f"/api/ontology/entities/{owner.id}/timeseries/points"
    window = {
        "project_id": str(project.id),
        "start": "2025-01-01T00:00:00Z",
        "end": "2025-12-31T00:00:00Z",
    }
    raw = user_client.get(path, params={**window, "granularity": "raw"})
    assert raw.status_code == 200, raw.text
    assert [point["value"] for point in raw.json()["points"]] == [12, 37]
    daily = user_client.get(path, params={**window, "granularity": "day"})
    assert daily.status_code == 200, daily.text
    assert [point["value"] for point in daily.json()["points"]] == [12]


def test_branch_copy_restriction_applies_to_original_source(
    db_session, project, normal_user, monkeypatch
):
    import uuid

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.ontology.timeseries import source_admission
    from backend.modules.ontology.timeseries.cohort import CohortSource
    from backend.modules.ontology.timeseries.direct_access import admitted_direct_fields
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    source = _seed_players(db_session, project)["Ada"]
    source_id = source.id
    add_member(
        db_session, project_id=project.id, user_id=normal_user.id,
        role="viewer", added_by=project.owner_id,
    )
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="restricted")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        copy = ensure_working_copy(
            db_session, source, resource_kind="entity", display_name=source.canonical_name
        )
        db_session.flush()
        copy_id = copy.id
        keys = define_dimension(db_session, project, "branch_aggregate", ["staff"])
        restrict_operation(
            db_session, keys, "entity", copy.id, "aggregate", "staff", property_name="points"
        )
        db_session.commit()
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(normal_user.id))),
        ):
            allowed = admitted_direct_fields(
                db_session, source_ids=[source_id], property_names=["points", "rebounds"],
                operation="aggregate",
            )
            monkeypatch.setattr(
                source_admission, "source_table_denials", lambda *args, **kwargs: (set(), {})
            )
            reference = CohortSource(uuid.uuid4(), source_id, copy_id)
            admitted, denied = source_admission.admitted_summary_sources(
                db_session, project_id=project.id, tenant_id=project.tenant_id,
                sources=[reference], property_names={"points", "rebounds"},
                required={"rebounds"},
            )
        assert allowed[source_id] == {"rebounds"}
        assert admitted == [reference]
        assert denied == [f"{reference.source_ref_id}/points"]


def test_direct_source_admission_refuses_privileged_session(db_session, project):
    from backend.modules.ontology.timeseries.direct_access import admitted_direct_fields
    from backend.modules.permissions.data_access.record_admission import UngovernedSession

    source = _seed_players(db_session, project)["Ada"]
    with owner_role(db_session), pytest.raises(UngovernedSession):
        admitted_direct_fields(
            db_session, source_ids=[source.id], property_names=["points"], operation="aggregate"
        )
