"""Tests for consolidated entity profile materialization."""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.entity_profiles.service as profile_mod
from backend.core.network.graph.analysis import build_project_graph, serialise_entity_graph
from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.core.ontology.registry.core import create_entity
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.service import (
    ensure_entity_profile,
    get_entity_profile,
    materialize_entity_profile,
    materialize_entity_profiles_for_ids,
    update_entity_profile_overrides,
)
from backend.modules.ontology.entity_profiles.sources import ProfileSources
from backend.modules.ontology.entity_profiles.summary import profile_summary_prompt
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.permissions.data_access.governance_worker import drain
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reader(project, admin_user):
    with _as(project, admin_user):
        yield


def _settle(session):
    @contextmanager
    def system_session():
        with owner_role(session):
            yield session

    drain(system_session)


def _envelope(session: Session, project: Project):
    return start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "r1", "identity": {"id": "1"}},
        trigger_kind="test",
        projector_id="test_entity_projector",
        write_scope=f"test:{project.id}",
        confidence=0.8,
        stage_statuses={"entity_projection": {"status": "running"}},
    )[1]


def _entity(session: Session, project: Project, name: str = "Acme"):
    entity = create_entity(
        session,
        project.id,
        "organization",
        name,
        {"region": "Midwest", "sector": "finance"},
        context="Regional account",
        projection_envelope=_envelope(session, project),
    )
    _settle(session)
    return entity


def test_profile_groups_claims_and_conflicts(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    envelope = _envelope(db_session, project)
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="region",
        value="Midwest",
        source_kind=AssetKind.DATATABLE,
        source_id=project.id,
        source_locator={"row_key": "r1", "identity": {"id": "1"}},
        tenant_id=project.tenant_id,
        projection_envelope=envelope,
    )
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="region",
        value="West",
        source_kind=AssetKind.DATATABLE,
        source_id=project.id,
        source_locator={"row_key": "r2", "identity": {"id": "2"}},
        tenant_id=project.tenant_id,
        projection_envelope=envelope,
    )
    db_session.flush()

    profile = materialize_entity_profile(db_session, entity)

    assert profile.display_name == "Acme"
    assert profile.summary == "Regional account"
    region_group = next(g for g in profile.claim_groups if g["property_name"] == "region")
    assert region_group["evidence_count"] == 2
    assert region_group["has_conflict"] is True
    assert profile.provenance_summary["conflict_count"] == 1
    assert profile.source_counts["property_provenance"] == 2


def test_stale_none_read_updates_the_existing_profile_instead_of_failing(
    db_session: Session,
    project: Project,
) -> None:
    """Two reads of an unprofiled entity each saw none and both inserted; the
    second died on the unique key and the entity page never loaded."""
    entity = _entity(db_session, project)
    first = materialize_entity_profile(db_session, entity)
    db_session.flush()

    # A caller whose own read predates the first insert.
    second = materialize_entity_profile(db_session, entity, existing_profile=None)

    assert second.id == first.id
    rows = db_session.exec(
        select(EntityProfile).where(col(EntityProfile.entity_id) == entity.id)
    ).all()
    assert len(rows) == 1


def test_bulk_profile_materialization_can_skip_llm_summary(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = _entity(db_session, project)
    entity.context_summary = ""
    db_session.add(entity)
    db_session.flush()

    def fail_if_called(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("bulk profile materialization should not call LLM summaries")

    monkeypatch.setattr(profile_mod, "_llm_generated_summary", fail_if_called)

    summary = materialize_entity_profiles_for_ids(
        db_session,
        [entity.id],
        generate_llm_summaries=False,
    )
    profile = get_entity_profile(db_session, entity.id)

    assert summary.profiles_materialized == 1
    assert profile is not None
    assert profile.summary.startswith("organization entity")


def test_bulk_profile_materialization_prefetches_sources(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _entity(db_session, project, name="Acme")
    second = _entity(db_session, project, name="Beta")
    envelope = _envelope(db_session, project)
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=first.id,
        property_name="region",
        value="Midwest",
        source_kind=AssetKind.DATATABLE,
        source_id=project.id,
        source_locator={"row_key": "r1", "identity": {"id": "1"}},
        tenant_id=project.tenant_id,
        projection_envelope=envelope,
    )
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=second.id,
        property_name="region",
        value="West",
        source_kind=AssetKind.DATATABLE,
        source_id=project.id,
        source_locator={"row_key": "r2", "identity": {"id": "2"}},
        tenant_id=project.tenant_id,
        projection_envelope=envelope,
    )
    db_session.flush()

    def fail_if_called(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("bulk profile materialization must prefetch profile sources")

    monkeypatch.setattr(profile_mod, "_profile_sources", fail_if_called)

    summary = materialize_entity_profiles_for_ids(
        db_session,
        [first.id, second.id],
        generate_llm_summaries=False,
    )
    first_profile = get_entity_profile(db_session, first.id)
    second_profile = get_entity_profile(db_session, second.id)

    assert summary.profiles_materialized == 2
    assert first_profile is not None
    assert first_profile.source_counts["property_provenance"] == 1
    assert second_profile is not None
    assert second_profile.source_counts["property_provenance"] == 1


def test_explicit_profile_materialization_can_use_llm_summary(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity = _entity(db_session, project)
    entity.context_summary = ""
    db_session.add(entity)
    db_session.flush()

    def fake_llm_summary(*args, **kwargs):  # noqa: ANN002, ANN003
        return "LLM-generated profile summary"

    monkeypatch.setattr(profile_mod, "_llm_generated_summary", fake_llm_summary)

    profile = materialize_entity_profile(db_session, entity, generate_llm_summary=True)

    assert profile.summary == "LLM-generated profile summary"


def test_profile_summary_prompt_omits_tabular_source_row_values(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    source_row = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=project.id,
        mapping_id=uuid.uuid4(),
        materialization_run_id=uuid.uuid4(),
        entity_id=entity.id,
        row_key="row-1",
        source_columns={"public_id": "A1", "secret_unmapped_note": "do not send"},
        identity_values={"public_id": "A1"},
    )

    prompt = profile_summary_prompt(
        entity,
        entity.properties or {},
        ProfileSources(
            property_rows=[],
            tabular_rows=[source_row],
            document_rows=[],
            source_rows=[],
        ),
    )

    assert "secret_unmapped_note" in prompt
    assert "do not send" not in prompt


def test_user_overrides_survive_rematerialization(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    entity = _entity(db_session, project)
    update_entity_profile_overrides(
        db_session,
        entity,
        actor_id=admin_user.id,
        authority="system",
        display_name="Acme Holdings",
        summary="User curated profile",
        properties={"region": "Central"},
    )
    db_session.flush()

    entity.canonical_name = "Generated Acme"
    entity.context_summary = "Generated summary"
    entity.properties = {"region": "West", "sector": "finance"}
    db_session.add(entity)
    db_session.flush()
    profile = materialize_entity_profile(db_session, entity)

    assert profile.display_name == "Acme Holdings"
    assert profile.summary == "User curated profile"
    assert profile.profile_properties["region"] == "Central"
    assert profile.generated_fields["display_name"] == "Generated Acme"
    assert set(profile.user_override_fields) >= {
        "display_name",
        "summary",
        "properties.region",
    }


def test_profile_overrides_rebase_on_entity_merge(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    keeper = _entity(db_session, project, name="Acme")
    retired = _entity(db_session, project, name="Acme Inc")
    update_entity_profile_overrides(
        db_session,
        retired,
        actor_id=admin_user.id,
        authority="system",
        summary="Retired user summary",
        properties={"relationship_owner": "Nadia"},
    )
    db_session.flush()

    keeper_id, retired_id = keeper.id, retired.id
    merge_entity_batch(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        keeper_entity_id=keeper_id,
        duplicate_entity_ids=[retired_id],
        actor_id=admin_user.id,
        canonical_name=None,
        note="same account",
    )
    db_session.flush()
    db_session.expire_all()

    keeper = db_session.get(Entity, keeper_id)
    assert keeper is not None
    profile = ensure_entity_profile(db_session, keeper)
    assert profile.profile_properties["relationship_owner"] == "Nadia"
    # The duplicate row and its own edit stay; the keeper carries a copy.
    assert survivor_ids(db_session, project_id=project.id, entity_ids=[retired_id]) == {
        retired_id: keeper_id
    }
    assert db_session.get(Entity, retired_id) is not None
    retired_profile = get_entity_profile(db_session, retired_id)
    assert retired_profile is not None
    assert retired_profile.profile_properties["relationship_owner"] == "Nadia"


def test_network_graph_uses_materialized_profile(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    entity = _entity(db_session, project)
    update_entity_profile_overrides(
        db_session,
        entity,
        actor_id=admin_user.id,
        authority="system",
        display_name="Acme Holdings",
        properties={"region": "Central"},
    )
    entity.properties = {"region": "Raw"}
    db_session.add(entity)
    db_session.flush()

    graph, entity_lookup = build_project_graph(db_session, project.id)
    nodes, _edges = serialise_entity_graph(graph, entity_lookup, {}, {})

    node = next(item for item in nodes if item["id"] == str(entity.id))
    assert node["label"] == "Acme Holdings"
    assert node["properties"]["region"] == "Central"
