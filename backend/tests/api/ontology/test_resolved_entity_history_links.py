"""Saved entity URLs retain complete cached history across identity resolution."""

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

import backend.modules.ontology.identity_resolution as ir
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from tests.integration.tabular.test_normalized_timeseries_cache import prepare
from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def merged_history(db_session, project, monkeypatch):
    _, source, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    revision, winners, members = _merge_pairs(db_session, project, pairs=1)
    keeper, member = winners[0], members[0]
    db_session.refresh(source)
    source.entity_id = member.id
    second = EntityTimeSeriesSourceRef(
        **{**source.model_dump(), "id": uuid.uuid4(), "entity_id": keeper.id}
    )
    coverage.source_count = 2
    db_session.add_all([source, second, coverage])
    db_session.commit()
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    db_session.refresh(member)
    assert member.archived_at is not None
    return revision, keeper, member


def _requests(client, entity_id, project_id):
    scope = {"project_id": str(project_id)}
    return [
        client.get(f"/api/ontology/entities/{entity_id}/timeseries", params=scope),
        client.get(
            f"/api/ontology/entities/{entity_id}/timeseries/score",
            params={
                **scope,
                "start": "2023-01-01T00:00:00Z",
                "end": "2023-04-01T00:00:00Z",
            },
        ),
        client.get(
            f"/api/network/entity/{entity_id}/timeseries-snapshot",
            params={**scope, "as_of": "2023-04-01T00:00:00Z"},
        ),
        client.get(f"/api/ontology/entities/{entity_id}/timeline", params=scope),
    ]


def test_saved_link_reads_all_cached_sources_and_rollback(
    admin_client, db_session, project, merged_history, monkeypatch
):
    revision, keeper, member = merged_history
    from backend.modules.ontology.timeseries import snapshot

    def unexpected_scan(*args, **kwargs):
        pytest.fail("A saved link must use the existing materialized cache")

    monkeypatch.setattr(snapshot, "query_datatable", unexpected_scan)
    game = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        canonical_name="Game",
        entity_type="game",
    )
    db_session.add(
        RelationshipTypeDefinition(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="appeared_in",
            display_name="Appeared in",
            from_entity_type=member.entity_type,
            to_entity_type="game",
            cardinality="many_to_many",
        )
    )
    db_session.add(game)
    db_session.flush()
    played_at = datetime(2023, 2, 1, tzinfo=timezone.utc)
    db_session.add(
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=member.id,
            to_entity_id=game.id,
            relationship_type="appeared_in",
            valid_from=played_at,
            valid_to=played_at,
        )
    )
    db_session.commit()
    canonical = _requests(admin_client, keeper.id, project.id)
    saved = _requests(admin_client, member.id, project.id)
    for expected, actual in zip(canonical, saved, strict=True):
        assert actual.status_code == 200, actual.text
        assert actual.json() == expected.json()
    summaries, points, values, timeline = [response.json() for response in saved]
    assert timeline["total"] == 1
    annotation = timeline["lanes"][0]["annotations"][0]
    assert annotation["kind"] == "event"
    assert annotation["start"] == annotation["end"]
    assert summaries[0]["source_count"] == 2
    assert points["point_count"] == 4
    assert values["values"][0]["value"] == 9.0
    assert values["values"][0]["source_count"] == 2

    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.parent_revision_id, tenant_id=project.tenant_id
    )
    db_session.commit()
    original = _requests(admin_client, member.id, project.id)
    assert all(response.status_code == 200 for response in original)
    assert original[0].json()[0]["source_count"] == 1
    assert original[1].json()["entity_id"] == str(member.id)
    assert original[1].json()["point_count"] == 2


@pytest.mark.parametrize("denied_target", ["member", "canonical"])
def test_saved_link_checks_both_objects(
    admin_client, db_session, project, merged_history, denied_target
):
    from backend.tests.support.guest_access import define_dimension, restrict_entity

    _, keeper, member = merged_history
    defined = define_dimension(db_session, project, "team", ["staff"])
    member_id = member.id
    restrict_entity(
        db_session, defined, member_id if denied_target == "member" else keeper.id, "staff"
    )
    db_session.commit()
    assert all(
        response.status_code == 404 for response in _requests(admin_client, member_id, project.id)
    )


def test_saved_link_cannot_cross_project_or_reopen_plain_archive(
    admin_client, db_session, project, merged_history
):
    _, keeper, member = merged_history
    assert all(
        response.status_code == 404 for response in _requests(admin_client, member.id, uuid.uuid4())
    )
    keeper.archived_at = datetime.now(timezone.utc)
    db_session.add(keeper)
    db_session.commit()
    assert all(
        response.status_code == 404 for response in _requests(admin_client, member.id, project.id)
    )
    assert all(
        response.status_code == 404 for response in _requests(admin_client, keeper.id, project.id)
    )


def test_saved_link_is_hidden_outside_its_branch(db_session, project):
    from backend.api.ontology.entity_history_access import entity_history_targets
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="history")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        revision, winners, members = _merge_pairs(db_session, project, pairs=1)
        ir.activate_entity_graph_revision(
            db_session, revision_id=revision.id, tenant_id=project.tenant_id
        )
        db_session.commit()
        member_id = members[0].id
        targets = entity_history_targets(db_session, member_id, project_id=project.id)
        assert [entity.id for entity in targets] == [member_id, winners[0].id]
    with pytest.raises(HTTPException) as error:
        entity_history_targets(db_session, member_id, project_id=project.id)
    assert error.value.status_code == 404


def test_saved_link_preserves_property_restrictions(
    admin_client, db_session, project, admin_user, merged_history
):
    from collections.abc import Iterator
    from contextlib import contextmanager

    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.governance_worker import drain
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.tuples import (
        AccessRequirements,
        ScopeRequirement,
    )
    from backend.tests.support.guest_access import (
        define_dimension,
        grant_principal,
        owner_role,
    )

    _, keeper, member = merged_history
    keys = define_dimension(db_session, project, "team", ["staff"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
    )
    with owner_role(db_session):
        for target in (keeper, member):
            set_rule_properties(
                db_session,
                project.id,
                AssetKind.ENTITY,
                target.id,
                uuid.uuid4(),
                {"score": requirement},
            )

    @contextmanager
    def system_session() -> Iterator:
        with owner_role(db_session):
            yield db_session

    drain(system_session)
    member_id = member.id
    db_session.commit()

    # Nobody is exempt by role: without a grant the history of a protected
    # property is unreadable through either record of the saved link.
    summary, history, _snapshot, _ = _requests(admin_client, member_id, project.id)
    assert summary.status_code == 200 and summary.json() == []
    assert history.status_code in (200, 404), history.text
    if history.status_code == 200:
        assert history.json()["points"] == []

    grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "staff")
    db_session.commit()
    summary, history, _snapshot, _ = _requests(admin_client, member_id, project.id)
    assert [row["property_name"] for row in summary.json()] == ["score"]
    assert history.status_code == 200 and history.json()["points"]
