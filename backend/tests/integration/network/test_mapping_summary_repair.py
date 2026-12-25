"""Summary repairs run on real cached history, without extraction or history writes."""

from copy import deepcopy
from datetime import timedelta

import pytest
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesCache
from backend.models.tables.tabular_output_repair import TabularOutputRepairBackup as Backup
from backend.modules.ontology.projection import runner
from backend.modules.ontology.tabular_mapping.output_repair_plan import enqueue_repair
from backend.modules.ontology.tabular_mapping.summary_repair import preview_summaries
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping
from tests.integration.ontology.test_entity_profile_native_idempotency import (
    _install_native_profile_migration_helpers,  # noqa: F401
)
from tests.integration.network.test_mapping_output_repair import execute
from tests.integration.tabular.test_timeseries_cache_completion import parent_fixture

pytestmark = pytest.mark.integration


def prepare(session, project, monkeypatch):
    table, source, mapping, ref, parent = parent_fixture(session, project, monkeypatch)
    rebuild_cache_for_mapping(
        session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    entity = session.get(Entity, source.entity_id)
    entity.properties = {**entity.properties, "score": 6, "other_stat": 7.5}
    parent.completed_at = utcnow() + timedelta(seconds=1)
    session.add_all([entity, parent])
    session.commit()

    def forbidden(*args, **kwargs):
        pytest.fail("Summary repair must not run full extraction")

    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", forbidden)
    return table, source, mapping, entity, ref


def queue(session, table, mapping, **kwargs):
    if not kwargs:
        _, token = preview_summaries(
            session, mapping=mapping, table=table, summaries={"score": "sum"}
        )
        kwargs = {"summaries": {"score": "sum"}, "token": token}
    run = enqueue_repair(session, mapping=mapping, table=table, actor_id=None, **kwargs)
    session.commit()
    return run


def test_sum_changes_only_summary_and_restores(db_session, project, monkeypatch):
    table, source, mapping, entity, ref = prepare(db_session, project, monkeypatch)
    for name in ("score", "other_stat"):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id, project_id=project.id, name=name, value_type="number"
            )
        )
    db_session.commit()
    cache = db_session.get(EntityTimeSeriesCache, ref.id)
    before = deepcopy(cache.model_dump())
    source_before = deepcopy(source.model_dump())
    run = queue(db_session, table, mapping)
    execute(db_session, table, mapping, run)
    db_session.refresh(entity)
    db_session.refresh(cache)
    source = db_session.get(type(source), source_before["id"])
    assert entity.properties["score"] == 12
    assert entity.properties["other_stat"] == 7.5
    profile = db_session.exec(
        select(EntityProfile).where(EntityProfile.entity_id == entity.id)
    ).one()
    assert profile.profile_properties["score"] == 12
    assert profile.generated_fields["properties"]["score"] == 12
    claims = {claim["property_name"]: claim for claim in profile.claim_groups}
    assert claims["score"]["current_value"] == 12
    typed = db_session.exec(
        select(OntologyPropertyValue).where(OntologyPropertyValue.entity_id == entity.id)
    ).all()
    assert [(row.property_name, row.value_number) for row in typed] == [("score", 12)]
    assert cache.model_dump() == before
    assert source.model_dump() == source_before
    assert mapping.mapping_config["time_series_properties"][0]["shadow"] == "sum"
    undo = queue(db_session, table, mapping, undo_run_id=run.id)
    execute(db_session, table, mapping, undo)
    db_session.refresh(entity)
    assert entity.properties["score"] == 6
    db_session.refresh(profile)
    assert profile.profile_properties["score"] == 6
    assert profile.generated_fields["properties"]["score"] == 6
    db_session.refresh(typed[0])
    assert typed[0].value_number == 6
    assert mapping.mapping_config["time_series_properties"][0]["shadow"] == "mean"


@pytest.mark.parametrize(
    "function,expected",
    [
        ("sum", 12),
        ("min", 3),
        ("max", 9),
        ("count", 2),
        ("first", 3),
        ("latest", 9),
    ],
)
def test_summary_functions_reuse_the_complete_series(
    db_session,
    project,
    monkeypatch,
    function,
    expected,
):
    table, _, mapping, entity, _ = prepare(db_session, project, monkeypatch)
    choices = {"score": function}
    _, token = preview_summaries(db_session, mapping=mapping, table=table, summaries=choices)
    run = queue(db_session, table, mapping, summaries=choices, token=token)
    execute(db_session, table, mapping, run)
    db_session.refresh(entity)
    assert entity.properties["score"] == expected


@pytest.mark.parametrize(
    "change", ["missing", "stale", "corrected", "source_scope", "entity_scope", "generation"]
)
def test_invalid_history_never_silently_changes_a_summary(db_session, project, monkeypatch, change):
    table, source, mapping, entity, ref = prepare(db_session, project, monkeypatch)
    run = queue(db_session, table, mapping)
    cache = db_session.get(EntityTimeSeriesCache, ref.id)
    if change == "missing":
        db_session.delete(cache)
    elif change == "stale":
        cache.updated_at = source.updated_at - timedelta(seconds=1)
        db_session.add(cache)
    elif change == "corrected":
        entity.properties = {**entity.properties, "score": 99}
        db_session.add(entity)
    elif change == "source_scope":
        import uuid

        source.tenant_id = uuid.uuid4()
        db_session.add(source)
    elif change == "entity_scope":
        import uuid

        entity.tenant_id = uuid.uuid4()
        db_session.add(entity)
    else:
        source.definition_fingerprint = "changed"
        db_session.add(source)
    db_session.commit()
    with pytest.raises(ValueError):
        execute(db_session, table, mapping, run)
    db_session.rollback()
    db_session.refresh(entity)
    assert entity.properties["score"] == (99 if change == "corrected" else 6)
    assert not db_session.exec(select(Backup).where(Backup.run_id == run.id)).all()


def test_interruption_resumes_without_double_summing(db_session, project, monkeypatch):
    table, _, mapping, entity, _ = prepare(db_session, project, monkeypatch)
    run = queue(db_session, table, mapping)
    calls = 0

    def checkpoint():
        nonlocal calls
        db_session.commit()
        calls += 1
        if calls == 2:
            raise InterruptedError("cancel after committed page")

    with pytest.raises(InterruptedError):
        execute(db_session, table, mapping, run, checkpoint)
    db_session.rollback()
    run.status = "cancelled"
    db_session.add(run)
    db_session.commit()
    resumed = queue(db_session, table, mapping, resume_run_id=run.id)
    execute(db_session, table, mapping, resumed)
    db_session.refresh(entity)
    assert entity.properties["score"] == 12
    assert resumed.rows_processed == 1


def test_restore_preserves_later_manual_change(db_session, project, monkeypatch):
    table, _, mapping, entity, _ = prepare(db_session, project, monkeypatch)
    run = queue(db_session, table, mapping)
    execute(db_session, table, mapping, run)
    entity.properties = {**entity.properties, "score": 99}
    db_session.add(entity)
    db_session.commit()
    undo = queue(db_session, table, mapping, undo_run_id=run.id)
    with pytest.raises(ValueError, match="cannot overwrite"):
        execute(db_session, table, mapping, undo)
    db_session.rollback()
    db_session.refresh(entity)
    assert entity.properties["score"] == 99


@pytest.mark.parametrize("function", ["first", "latest"])
def test_ordered_summary_refuses_ambiguous_timestamp(db_session, project, monkeypatch, function):
    table, _, mapping, _, ref = prepare(db_session, project, monkeypatch)
    cache = db_session.get(EntityTimeSeriesCache, ref.id)
    cache.observed_at = [cache.observed_at[0], cache.observed_at[0]]
    cache.value_number = [3, 9]
    db_session.add(cache)
    db_session.commit()
    choices = {"score": function}
    _, token = preview_summaries(db_session, mapping=mapping, table=table, summaries=choices)
    run = queue(db_session, table, mapping, summaries=choices, token=token)
    with pytest.raises(ValueError, match="share the first or latest timestamp"):
        execute(db_session, table, mapping, run)


def test_empty_observations_do_not_invent_a_count(db_session, project, monkeypatch):
    table, _, mapping, entity, ref = prepare(db_session, project, monkeypatch)
    cache = db_session.get(EntityTimeSeriesCache, ref.id)
    cache.value_number = [None] * len(cache.observed_at)
    entity.properties = {"other_stat": 7.5}
    db_session.add_all([cache, entity])
    db_session.commit()
    choices = {"score": "count"}
    _, token = preview_summaries(db_session, mapping=mapping, table=table, summaries=choices)
    run = queue(db_session, table, mapping, summaries=choices, token=token)
    execute(db_session, table, mapping, run)
    db_session.refresh(entity)
    assert entity.properties == {"other_stat": 7.5}


def test_resolved_profile_sums_all_its_source_buckets_once(db_session, project, monkeypatch):
    import uuid

    from backend.models.knowledge.identity_resolution_graph import (
        EntityGraphRevision,
        EntityGraphRevisionMembership,
    )
    from backend.models.tables.tabular_timeseries_sources import (
        EntityTimeSeriesSourceRef,
        EntityTimeSeriesSourceRefCoverage,
    )
    from backend.modules.ontology.entity_profiles.service import materialize_entity_profiles_for_ids

    table, source, mapping, entity, ref = prepare(db_session, project, monkeypatch)
    second = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Second stint",
        properties={"score": 2},
    )
    canonical = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Resolved player",
        properties={"score": 14 / 3, "unchanged": "kept"},
    )
    db_session.add_all([second, canonical])
    db_session.flush()
    second_source = EntityTimeSeriesSourceRef(
        **{
            k: v
            for k, v in source.model_dump().items()
            if k not in {"id", "entity_id", "identity_filter_key", "identity_filter"}
        },
        entity_id=second.id,
        identity_filter_key="player-2",
        identity_filter={"playerid": 2},
    )
    db_session.add(second_source)
    db_session.flush()
    original_cache = db_session.get(EntityTimeSeriesCache, ref.id)
    db_session.add(
        EntityTimeSeriesCache(
            **{
                k: v
                for k, v in original_cache.model_dump().items()
                if k
                not in {
                    "id",
                    "entity_id",
                    "source_ref_id",
                    "observed_at",
                    "value_number",
                    "updated_at",
                }
            },
            id=uuid.uuid5(uuid.NAMESPACE_URL, f"lodge:timeseries:{second_source.id}:score"),
            entity_id=second.id,
            source_ref_id=second_source.id,
            observed_at=[original_cache.observed_at[0]],
            value_number=[2],
            updated_at=utcnow(),
        )
    )
    coverage = db_session.exec(
        select(EntityTimeSeriesSourceRefCoverage).where(
            EntityTimeSeriesSourceRefCoverage.mapping_id == mapping.id
        )
    ).one()
    coverage.source_count = 2
    db_session.add(coverage)
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    for member in [entity, second]:
        db_session.add(
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=member.id,
                membership_status="merged",
            )
        )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()
    # A profile correction remains authoritative over the generated summary.
    materialize_entity_profiles_for_ids(db_session, [canonical.id], generate_llm_summaries=False)
    profile = db_session.exec(
        select(EntityProfile).where(EntityProfile.entity_id == canonical.id)
    ).one()
    profile.user_overrides = {"properties": {"score": 99}}
    db_session.add(profile)
    db_session.commit()
    run = queue(db_session, table, mapping)
    execute(db_session, table, mapping, run)
    for row, expected in [(entity, 12), (second, 2), (canonical, 14)]:
        db_session.refresh(row)
        assert row.properties["score"] == expected
    db_session.refresh(profile)
    assert profile.profile_properties["score"] == 99
    assert canonical.properties["unchanged"] == "kept"
    assert run.rows_processed == 3
