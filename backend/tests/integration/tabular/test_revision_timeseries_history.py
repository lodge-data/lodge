"""Activated merge revisions expose every source without rewriting its history."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import select

import backend.modules.ontology.identity_resolution as ir
from backend.models.base import utcnow
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesCache,
    EntityTimeSeriesPropertyRef,
)
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef
from backend.modules.ontology.timeseries import snapshot
from backend.modules.ontology.timeseries.cache_read import cached_points
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
    list_direct_observations,
)
from backend.modules.ontology.timeseries.source_ref_membership import datatable_backed_entity_ids
from backend.modules.ontology.timeseries.source_refs import list_entity_timeseries_refs
from tests.integration.tabular.test_normalized_timeseries_cache import prepare
from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("legacy", [False, True])
def test_revision_merge_preserves_cached_and_direct_history_and_rollback(
    db_session, project, monkeypatch, legacy
):
    _, source, coverage, mapping, _ = prepare(db_session, project, monkeypatch)
    revision, winners, retired = _merge_pairs(db_session, project, pairs=1)
    keeper, member = winners[0], retired[0]
    db_session.refresh(source)
    source.entity_id = member.id
    second = EntityTimeSeriesSourceRef(
        **{**source.model_dump(), "id": uuid.uuid4(), "entity_id": keeper.id}
    )
    coverage.source_count = 2
    db_session.add_all([source, second, coverage])
    db_session.commit()
    if legacy:
        from backend.modules.ontology.timeseries import cache_normalized, cache_source

        refs_to_persist = list_entity_timeseries_refs(
            db_session,
            entity_ids=[keeper.id, member.id],
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        db_session.delete(coverage)
        db_session.add_all(
            [
                EntityTimeSeriesPropertyRef(**ref.model_dump())
                for refs in refs_to_persist.values()
                for ref in refs
            ]
        )
        db_session.commit()
        monkeypatch.setattr(cache_source, "mapped_source", cache_normalized.mapped_source)
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    for entity, year, value in ((keeper, 2022, 4), (member, 2024, 8)):
        insert_entity_timeseries_observation(
            db_session,
            entity=entity,
            property_name="rating",
            value_type="number",
            observed_at=datetime(year, 1, 1, tzinfo=timezone.utc),
            value=value,
            evidence=f"Source record {year}",
            actor_id=None,
        )
    db_session.commit()
    cache_before = {
        row.id: row.model_dump() for row in db_session.exec(select(EntityTimeSeriesCache)).all()
    }
    direct_before = {
        row.id: row.model_dump()
        for row in db_session.exec(select(EntityTimeSeriesObservation)).all()
    }

    def refs():
        return list_entity_timeseries_refs(
            db_session,
            entity_ids=[keeper.id],
            project_id=project.id,
            tenant_id=project.tenant_id,
        )[keeper.id]

    assert len(refs()) == 1
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    merged_refs = refs()
    assert {row.entity_id for row in merged_refs} == {keeper.id, member.id}
    assert datatable_backed_entity_ids(
        db_session,
        entity_ids=[keeper.id],
        tenant_id=project.tenant_id,
        project_id=project.id,
        property_names=["score"],
    ) == {keeper.id}

    def unexpected_scan(*args, **kwargs):
        pytest.fail("Resolution must keep every source on the cached read path")

    monkeypatch.setattr(snapshot, "query_datatable", unexpected_scan)
    result = snapshot.read_entity_timeseries_snapshot(
        db_session, entity=keeper, tenant_id=project.tenant_id, as_of=datetime(2025, 1, 1)
    )
    values = {row.property_name: row for row in result.values}
    assert values["score"].value == 9.0
    assert values["score"].source_count == 2
    assert values["rating"].value == 8
    assert values["rating"].first_observed_at.year == 2022
    points = cached_points(
        db_session,
        refs=merged_refs,
        start=datetime(2023, 1, 1),
        end=datetime(2023, 4, 1),
        granularity="raw",
        limit=10,
    )
    assert len(points) == 4
    assert {point["source_ref_id"] for point in points} == {str(ref.id) for ref in merged_refs}
    direct = list_direct_observations(
        db_session, entity_ids=[keeper.id], tenant_id=project.tenant_id
    )
    assert {row.value for row in direct} == {4, 8}
    assert {row.entity_id for row in direct} == {keeper.id}
    db_session.refresh(keeper)
    assert keeper.properties["hometown"] == "Town 0"
    assert "G. Retired 0" in keeper.aliases

    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.parent_revision_id, tenant_id=project.tenant_id
    )
    db_session.commit()
    assert len(refs()) == 1
    direct = list_direct_observations(
        db_session, entity_ids=[keeper.id], tenant_id=project.tenant_id
    )
    assert [row.value for row in direct] == [4]
    assert cache_before == {
        row.id: row.model_dump() for row in db_session.exec(select(EntityTimeSeriesCache)).all()
    }
    assert direct_before == {
        row.id: row.model_dump()
        for row in db_session.exec(select(EntityTimeSeriesObservation)).all()
    }


def test_membership_expansion_obeys_project_tenant_and_branch(db_session, project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.ontology.timeseries.resolution_sources import source_owners

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="history")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        revision, keepers, members = _merge_pairs(db_session, project, pairs=1)
        ir.activate_entity_graph_revision(
            db_session, revision_id=revision.id, tenant_id=project.tenant_id
        )
        db_session.commit()
        keeper_id, member_id = keepers[0].id, members[0].id
        assert source_owners(
            db_session, entity_ids=[keeper_id], project_id=project.id, tenant_id=project.tenant_id
        ) == {keeper_id: {keeper_id}, member_id: {keeper_id}}
        assert source_owners(
            db_session, entity_ids=[keeper_id], project_id=project.id, tenant_id=uuid.uuid4()
        ) == {keeper_id: {keeper_id}}
        assert source_owners(
            db_session, entity_ids=[keeper_id], project_id=uuid.uuid4(), tenant_id=project.tenant_id
        ) == {keeper_id: {keeper_id}}
    # Even with branch rows in the identity map, Main cannot see their membership.
    assert source_owners(
        db_session, entity_ids=[keeper_id], project_id=project.id, tenant_id=project.tenant_id
    ) == {keeper_id: {keeper_id}}


@pytest.mark.parametrize("merged", [False, True])
@pytest.mark.parametrize("copy_member", [False, True])
def test_working_copy_inherits_cached_and_direct_source_coverage(
    db_session, project, monkeypatch, merged, copy_member
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    _, source, _, mapping, _ = prepare(db_session, project, monkeypatch)
    revision, keepers, members = _merge_pairs(db_session, project, pairs=1)
    keeper, member = keepers[0], members[0]
    source_entity = member if merged else keeper
    source_entity_id = source_entity.id
    source.entity_id = source_entity_id
    db_session.add(source)
    db_session.commit()
    rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    insert_entity_timeseries_observation(
        db_session,
        entity=source_entity,
        property_name="rating",
        value_type="number",
        observed_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
        value=8,
        evidence="Persisted source history",
        actor_id=None,
    )
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="copy-history")
    db_session.add(branch)
    db_session.commit()
    if copy_member and merged:
        with selected_branch_scope(branch.id):
            ensure_working_copy(
                db_session, member, resource_kind="entity", display_name=member.canonical_name
            )
            db_session.commit()
    if merged:
        ir.activate_entity_graph_revision(
            db_session, revision_id=revision.id, tenant_id=project.tenant_id
        )
        db_session.commit()
    original_source_id = source.id

    def unexpected_scan(*args, **kwargs):
        pytest.fail("A branch copy must retain the cached history path")

    monkeypatch.setattr(snapshot, "query_datatable", unexpected_scan)
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, keeper, resource_kind="entity", display_name=keeper.canonical_name
        )
        db_session.flush()
        refs = list_entity_timeseries_refs(
            db_session,
            entity_ids=[working.id],
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_names=["score"],
        )
        assert {ref.entity_id for ref in refs.get(working.id, [])} == {source_entity_id}
        assert datatable_backed_entity_ids(
            db_session,
            entity_ids=[working.id],
            project_id=project.id,
            tenant_id=project.tenant_id,
            property_names=["score"],
        ) == {working.id}
        result = snapshot.read_entity_timeseries_snapshot(
            db_session, entity=working, tenant_id=project.tenant_id, as_of=datetime(2025, 1, 1)
        )
        values = {row.property_name: row for row in result.values}
        assert values["score"].value == 9.0
        assert values["score"].first_observed_at == datetime(2023, 1, 1)
        assert values["score"].last_observed_at == datetime(2023, 3, 1)
        assert values["rating"].value == 8
        assert {
            row.entity_id
            for row in list_direct_observations(
                db_session,
                entity_ids=[working.id],
                tenant_id=project.tenant_id,
            )
        } == {working.id}
    # Reading a copy must not move or rewrite its inherited source.
    persisted = db_session.get(EntityTimeSeriesSourceRef, original_source_id)
    assert persisted is not None and persisted.entity_id == source_entity_id


def test_working_copy_history_expansion_obeys_visibility_and_scope(db_session, project):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.ontology.timeseries.resolution_sources import source_owners
    from backend.modules.project_branches.copy_on_write import ensure_working_copy

    revision, keepers, members = _merge_pairs(db_session, project, pairs=1)
    keeper, member = keepers[0], members[0]
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="private-history"
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, keeper, resource_kind="entity", display_name=keeper.canonical_name
        )
        db_session.flush()
        own = {working.id: {working.id}}
        assert source_owners(
            db_session, entity_ids=[working.id], project_id=project.id, tenant_id=project.tenant_id
        ) == {**own, keeper.id: {working.id}, member.id: {working.id}}
        for tenant_id, project_id in (
            (uuid.uuid4(), project.id),
            (project.tenant_id, uuid.uuid4()),
        ):
            assert (
                source_owners(
                    db_session, entity_ids=[working.id], project_id=project_id, tenant_id=tenant_id
                )
                == own
            )
        working.archived_at = utcnow()
        db_session.add(working)
        db_session.flush()
        assert (
            source_owners(
                db_session,
                entity_ids=[working.id],
                project_id=project.id,
                tenant_id=project.tenant_id,
            )
            == own
        )
    assert (
        source_owners(
            db_session, entity_ids=[working.id], project_id=project.id, tenant_id=project.tenant_id
        )
        == own
    )
    assert source_owners(
        db_session, entity_ids=[keeper.id], project_id=project.id, tenant_id=project.tenant_id
    ) == {keeper.id: {keeper.id}, member.id: {keeper.id}}
