"""Contract and write-path tests for generic agent ontology corrections."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_correction_tool import CorrectOntologyRecordsTool
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import EntityMergeHistory
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_graph_fact_proposals import (
    OntologyGraphFactProposal,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("acting_admin")]


def _tool() -> CorrectOntologyRecordsTool:
    return CorrectOntologyRecordsTool(lambda: None, uuid.uuid4())


def _types(session: Session, project: Project) -> None:
    session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="facility",
                display_name="Facility",
                properties=[
                    {"name": name, "type": kind, "temporal": False}
                    for name, kind in (
                        ("county_fips", "string"),
                        ("research_checkpoint", "string"),
                        ("terminal_assessment", "string"),
                        ("verified", "boolean"),
                    )
                ],
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="geographic_area",
                display_name="Geographic area",
            ),
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="located_in",
                display_name="Located in",
                from_entity_type="facility",
                to_entity_type="geographic_area",
                cardinality="many_to_one",
            ),
        ]
    )
    session.commit()


def _entity(session: Session, project: Project, entity_type: str, name: str) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _context(session: Session, project: Project, admin_user) -> AgentInvocationContext:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="ontology correction",
    )
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    return AgentInvocationContext(
        conversation_id=conversation.id,
        model_id="test-model",
        tool_name="correct_ontology_records",
        tool_call_id="correction-1",
        turn_index=0,
        user_id=admin_user.id,
    )


def _auth(user) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


async def test_schema_exposes_full_generic_id_based_corrections() -> None:
    tool = _tool()
    assert tool.mutation_kind({}) == "ontology_write"
    schema = tool.schema()
    assert schema["name"] == "correct_ontology_records"
    assert set(schema["parameters"]["properties"]) == {
        "profile_patches",
        "relationship_upserts",
        "entity_merges",
        "relationship_merges",
        "time_series_observations",
        "observation_deletions",
    }
    serialized = json.dumps(schema).lower()
    assert "county" not in serialized
    assert "weather zone" not in serialized


async def test_empty_and_oversized_calls_fail_before_database_access() -> None:
    tool = _tool()
    empty = await tool.execute({})
    assert empty == {"ok": False, "error": "at least one correction is required"}
    oversized = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(uuid.uuid4()),
                    "property_name": "x",
                    "value": index,
                    "evidence": "verified",
                }
                for index in range(401)
            ]
        }
    )
    assert oversized["ok"] is False
    assert "too many corrections" in oversized["error"]


async def test_relationship_patch_and_merge_use_governed_boundaries(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _types(db_session, project)
    keeper = _entity(db_session, project, "facility", "Plant One")
    victim = _entity(db_session, project, "facility", "Plant 1")
    area = _entity(db_session, project, "geographic_area", "Dane County")
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "refresh_network_projection_after_write",
        lambda *_args, **_kwargs: None,
    )
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )
    tool.set_invocation_context(_context(db_session, project, admin_user))

    result = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(keeper.id),
                    "property_name": "county_fips",
                    "value": "55025",
                    "evidence": "Verified against the source county field.",
                }
            ],
            "relationship_upserts": [
                {
                    "from_entity_id": str(keeper.id),
                    "to_entity_id": str(area.id),
                    "type": "located_in",
                    "valid_from": "2022",
                    "valid_to": "2024",
                    "evidence": "Facility record explicitly names Dane County.",
                }
            ],
            "entity_merges": [
                {
                    "keeper_entity_id": str(keeper.id),
                    "victim_entity_id": str(victim.id),
                    "evidence": "Exact shared facility identifier F-100.",
                }
            ],
        }
    )

    assert result["ok"] is True
    assert result["corrections_applied"] == 3
    # A merged record is kept as an archive so a split can restore it.
    merged_away = db_session.get(Entity, victim.id)
    assert merged_away is not None and merged_away.archived_reason == "merge"
    relationship = db_session.exec(
        select(EntityRelationship).where(
            EntityRelationship.from_entity_id == keeper.id,
            EntityRelationship.to_entity_id == area.id,
            EntityRelationship.relationship_type == "located_in",
        )
    ).one()
    assert relationship.review_status == "accepted"
    assert relationship.valid_from is not None
    assert relationship.valid_from.year == 2022
    assert relationship.valid_to is not None
    assert relationship.valid_to.year == 2024
    history = db_session.exec(
        select(EntityMergeHistory).where(EntityMergeHistory.retired_entity_id == victim.id)
    ).one()
    assert history.keeper_entity_id == keeper.id


async def test_sparse_time_series_observation_writes_without_datatable(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _types(db_session, project)
    facility = _entity(db_session, project, "facility", "Observed facility")
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "refresh_network_projection_after_write",
        lambda *_args, **_kwargs: None,
    )
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )
    result = await tool.execute(
        {
            "time_series_observations": [
                {
                    "entity_id": str(facility.id),
                    "property_name": "operating_status",
                    "observed_at": "2026-08-31T12:00:00Z",
                    "valid_from": "2025-01-01T00:00:00Z",
                    "valid_to": "2025-12-31T23:59:59Z",
                    "value": "active",
                    "value_type": "string",
                    "evidence": "The opened annual report states this operating period.",
                }
            ]
        }
    )

    assert result["ok"] is True
    assert result["corrections_applied"] == 1
    observation = db_session.exec(
        select(EntityTimeSeriesObservation).where(
            EntityTimeSeriesObservation.entity_id == facility.id
        )
    ).one()
    assert observation.value == "active"
    assert observation.valid_from is not None
    assert observation.valid_to is not None


async def test_exact_time_series_observation_deletion_refreshes_shadow(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    facility = _entity(db_session, project, "facility", "Observed facility")
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "refresh_network_projection_after_write",
        lambda *_args, **_kwargs: None,
    )
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )
    inserted = await tool.execute(
        {
            "time_series_observations": [
                {
                    "entity_id": str(facility.id),
                    "property_name": "occupation",
                    "observed_at": "2026-03-01T12:00:00Z",
                    "valid_from": "2026-03-01T00:00:00Z",
                    "value": "Wide receivers coach",
                    "value_type": "string",
                    "evidence": "The stale point is not supported by the reviewed source.",
                },
                {
                    "entity_id": str(facility.id),
                    "property_name": "occupation",
                    "observed_at": "2026-09-21T12:00:00Z",
                    "valid_from": "2026-09-21T00:00:00Z",
                    "value": "Head Boys Cross Country Coach",
                    "value_type": "string",
                    "evidence": "The reviewed school source names this current role.",
                },
            ]
        }
    )
    stale_id = inserted["time_series_observations"][0]["observation_id"]

    result = await tool.execute(
        {
            "observation_deletions": [
                {
                    "observation_id": stale_id,
                    "entity_id": str(facility.id),
                    "property_name": "occupation",
                    "evidence": (
                        "This exact duplicate was the stale open point identified during review."
                    ),
                }
            ]
        }
    )

    assert result["ok"] is True
    assert result["corrections_applied"] == 1
    assert result["observation_deletions"][0]["observation_id"] == stale_id
    db_session.expire_all()
    assert db_session.get(EntityTimeSeriesObservation, uuid.UUID(stale_id)) is None
    refreshed = db_session.get(Entity, facility.id)
    assert refreshed is not None
    assert refreshed.properties["occupation"] == "Head Boys Cross Country Coach"


async def test_projection_refresh_failure_does_not_rollback_corrections(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _types(db_session, project)
    facility = _entity(db_session, project, "facility", "Committed facility")
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "refresh_network_projection_after_write",
        lambda *_args, **_kwargs: "graph refresh: inherited Main projection",
    )
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )

    result = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(facility.id),
                    "property_name": "research_checkpoint",
                    "value": "complete",
                    "evidence": "Verified from the governed packet evidence.",
                }
            ]
        }
    )

    assert result["ok"] is True
    assert result["warnings"] == ["graph refresh: inherited Main projection"]
    db_session.expire_all()
    proposal = db_session.exec(
        select(OntologyGraphFactProposal).where(
            col(OntologyGraphFactProposal.target_entity_id) == facility.id,
            col(OntologyGraphFactProposal.property_name) == "research_checkpoint",
        )
    ).one()
    assert proposal.status == "accepted"


async def test_profile_patch_forks_inherited_entity_before_branch_mutation(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inherited = _entity(db_session, project, "facility", "Main facility")
    inherited_id = inherited.id
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Correction branch",
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "refresh_network_projection_after_write",
        lambda *_args, **_kwargs: None,
    )
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )
    tool.set_invocation_context(_context(db_session, project, admin_user))

    with project_branch_scope(branch.id):
        result = await tool.execute(
            {
                "profile_patches": [
                    {
                        "entity_id": str(inherited_id),
                        "property_name": "terminal_assessment",
                        "value": "complete",
                        "evidence": "The athlete research checkpoint was verified.",
                    }
                ]
            }
        )

    assert result["ok"] is True
    patched_id = uuid.UUID(result["profile_patches"][0]["entity_id"])
    assert patched_id != inherited_id

    db_session.expire_all()
    main = db_session.exec(
        select(Entity)
        .where(Entity.id == inherited_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    working = db_session.exec(
        select(Entity)
        .where(Entity.id == patched_id)
        .where(col(Entity.project_branch_id) == branch.id)
        .execution_options(include_all_project_branches=True)
    ).one()
    change = db_session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.resource_kind == "entity")
        .where(ProjectBranchChange.logical_resource_id == inherited_id)
        .execution_options(include_all_project_branches=True)
    ).one()

    assert "terminal_assessment" not in main.properties
    assert working.properties["terminal_assessment"] == "complete"
    assert change.resource_id == working.id


async def test_evidence_is_rejected_instead_of_silently_truncated(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    entity = _entity(db_session, project, "facility", "Evidence test")
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )

    result = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(entity.id),
                    "property_name": "verified",
                    "value": True,
                    "evidence": "x" * 4001,
                }
            ]
        }
    )

    assert result["ok"] is False
    assert "must not exceed 4000 characters" in result["error"]
    assert db_session.exec(select(OntologyGraphFactProposal)).all() == []


async def test_cross_type_merge_is_rejected_atomically(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _types(db_session, project)
    facility = _entity(db_session, project, "facility", "Milwaukee Facility")
    area = _entity(db_session, project, "geographic_area", "Milwaukee")
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "refresh_network_projection_after_write",
        lambda *_args, **_kwargs: None,
    )
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )

    result = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(facility.id),
                    "property_name": "verified",
                    "value": True,
                    "evidence": "This write must roll back with the invalid merge.",
                }
            ],
            "entity_merges": [
                {
                    "keeper_entity_id": str(area.id),
                    "victim_entity_id": str(facility.id),
                    "evidence": "Same label only.",
                }
            ],
        }
    )

    assert result["ok"] is False
    assert "same entity type" in result["error"]
    assert db_session.get(Entity, facility.id) is not None
    assert db_session.exec(select(OntologyGraphFactProposal)).all() == []


async def test_foreign_project_entity_id_is_rejected(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
) -> None:
    other_project = Project(name="Other project", owner_id=admin_user.id)
    db_session.add(other_project)
    db_session.commit()
    db_session.refresh(other_project)
    foreign = _entity(db_session, other_project, "facility", "Foreign facility")
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=_auth(admin_user),
    )

    result = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(foreign.id),
                    "property_name": "verified",
                    "value": True,
                    "evidence": "Should never cross the project boundary.",
                }
            ]
        }
    )

    assert result["ok"] is False
    assert "does not identify a live entity in this project" in result["error"]
    assert db_session.exec(select(OntologyGraphFactProposal)).all() == []


async def test_viewer_without_editor_access_cannot_correct(
    db_session: Session,
    project: Project,
    normal_user,
    session_factory,
) -> None:
    entity = _entity(db_session, project, "facility", "Protected facility")
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=normal_user.id,
        auth_user=_auth(normal_user),
    )

    result = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(entity.id),
                    "property_name": "verified",
                    "value": True,
                    "evidence": "Unauthorized mutation attempt.",
                }
            ]
        }
    )

    # The refusal is pinned by REASON, not merely by ok=False: without the
    # message this would still pass if the tool started refusing for some
    # unrelated reason. The wording no longer names a role because roles stopped
    # being the unit of authority, and because handing an agent the internal
    # capability vocabulary is an enumeration surface.
    assert result == {
        "ok": False,
        "error": "You do not have permission to correct ontology data in this project",
    }


async def test_authenticated_actor_must_match_audit_actor(
    project: Project,
    admin_user,
    normal_user,
    session_factory,
) -> None:
    tool = CorrectOntologyRecordsTool(
        session_factory,
        project.id,
        user_id=normal_user.id,
        auth_user=_auth(admin_user),
    )

    result = await tool.execute(
        {
            "profile_patches": [
                {
                    "entity_id": str(uuid.uuid4()),
                    "property_name": "verified",
                    "value": True,
                    "evidence": "A mismatched actor must fail before lookup.",
                }
            ]
        }
    )

    assert result == {
        "ok": False,
        "error": "ontology correction actor does not match authenticated user",
    }
