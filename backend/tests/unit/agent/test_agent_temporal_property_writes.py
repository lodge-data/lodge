"""The in-app agent's entity writes follow the temporal-property rule too.

``materialize_ontology_records`` (batch creates) refuses a flat value for a
temporal property per record, stores dated values as observations, and
returns relationship hints; ``correct_ontology_records`` refuses a profile
patch to a temporal property and names its own observation group instead.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.core.agent.materialize_tool import MaterializeOntologyRecordsTool
from backend.core.agent.ontology_correction_tool import CorrectOntologyRecordsTool
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("acting_admin")]


def _types(session: Session, project: Project) -> None:
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    session.add(
        EntityTypeDefinition(
            **scoped,
            name="person",
            display_name="Person",
            properties=[
                {"name": "occupation", "type": "string", "temporal": True},
                {"name": "employer", "type": "string"},
            ],
        )
    )
    session.add(EntityTypeDefinition(**scoped, name="organization", display_name="Org"))
    session.commit()


def _no_projection_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "refresh_network_projection_after_write",
        lambda *_args, **_kwargs: None,
    )


async def test_materialize_refuses_flat_stores_dated_and_hints_per_record(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _types(db_session, project)
    _no_projection_refresh(monkeypatch)
    tool = MaterializeOntologyRecordsTool(session_factory, project.id, user_id=admin_user.id)
    result = await tool.execute(
        {
            "entities": [
                {"type": "organization", "name": "Acme"},
                {"type": "person", "name": "Flat Fran", "properties": {"occupation": "Chef"}},
                {
                    "type": "person",
                    "name": "Dated Dee",
                    "properties": {
                        "occupation": [
                            {"value": "Line cook", "valid_from": "2015", "valid_to": "2018"},
                            {"value": "Chef", "valid_from": "2019-03-01"},
                        ],
                        "employer": "Acme",
                    },
                },
            ]
        }
    )
    assert result["ok"] is True, result
    created = {row["name"]: row for row in result["entities"]}
    assert set(created) == {"Acme", "Dated Dee"}
    assert created["Dated Dee"]["dated_values"] == 2
    [refusal] = result["errors"]
    assert "Flat Fran" in refusal and "'occupation'" in refusal and "time-varying" in refusal
    assert "correct_ontology_records.time_series_observations" in refusal
    db_session.expire_all()
    assert db_session.exec(select(Entity).where(Entity.canonical_name == "Flat Fran")).all() == []
    dee_id = created["Dated Dee"]["entity_id"]
    values = sorted(
        row.value
        for row in db_session.exec(
            select(EntityTimeSeriesObservation).where(
                EntityTimeSeriesObservation.entity_id == dee_id
            )
        )
    )
    assert values == ["Chef", "Line cook"]
    [hint] = result["hints"]
    assert hint["property_name"] == "employer"
    assert hint["matches"][0]["entity_id"] == created["Acme"]["entity_id"]


async def test_materialize_refuses_a_dated_value_without_valid_from(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _types(db_session, project)
    _no_projection_refresh(monkeypatch)
    tool = MaterializeOntologyRecordsTool(session_factory, project.id, user_id=admin_user.id)
    result = await tool.execute(
        {
            "entities": [
                {"type": "person", "name": "Dee", "properties": {"occupation": {"value": "x"}}}
            ]
        }
    )
    assert result["ok"] is False
    assert "no valid_from" in result["error"]


async def test_correction_profile_patch_to_a_temporal_property_is_refused(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _types(db_session, project)
    _no_projection_refresh(monkeypatch)
    person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Dee",
    )
    db_session.add(person)
    db_session.commit()
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=admin_user.is_admin,
            tenant_id=admin_user.tenant_id,
        ),
    )
    result = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(person.id),
                    "property_name": "occupation",
                    "value": "Chef",
                    "evidence": "Profile page lists the role.",
                }
            ]
        }
    )
    assert result["ok"] is False
    assert "'occupation'" in result["error"] and "time-varying" in result["error"]
    assert "correct_ontology_records.time_series_observations" in result["error"]
    assert str(person.id) in result["error"]
    # The dated form belongs to the observation group, so it is not offered here.
    assert '"properties"' not in result["error"]
    db_session.expire_all()
    stored = db_session.get(Entity, person.id)
    assert stored is not None and "occupation" not in (stored.properties or {})
