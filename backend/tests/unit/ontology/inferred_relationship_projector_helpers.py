"""Helpers for inferred relationship projector unit tests."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.inferred_relationships.projectors import (
    RelationshipInferenceCandidate,
    RelationshipInferenceResult,
)
from backend.modules.ontology.projection.contract import start_projection_run


class FakeInferenceAdapter:
    def __init__(self, result: RelationshipInferenceResult):
        self.result = result
        self.calls: list[tuple[uuid.UUID, uuid.UUID]] = []

    def infer_relationship(
        self,
        candidate: RelationshipInferenceCandidate,
    ) -> RelationshipInferenceResult:
        self.calls.append((candidate.from_entity.id, candidate.to_entity.id))
        return self.result


def seed_entity_types(session: Session, project: Project) -> None:
    create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
    )
    create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="organization",
        display_name="Organization",
    )
    session.flush()


def projection(session: Session, project: Project):
    return start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        trigger_kind="test",
        projector_id="test_entity_projector",
        write_scope="test_entity_projector",
        stage_statuses={"entity_projection": {"status": "running"}},
    )


def seed_entities(session: Session, project: Project):
    _run, envelope = projection(session, project)
    ada = create_entity(
        session,
        project.id,
        "person",
        "Ada Lovelace",
        properties={"role": "mathematician", "team": "analytics"},
        projection_envelope=envelope,
    )
    grace = create_entity(
        session,
        project.id,
        "person",
        "Grace Hopper",
        properties={"role": "engineer", "team": "platform"},
        projection_envelope=envelope,
    )
    lab = create_entity(
        session,
        project.id,
        "organization",
        "Lovelace Lab",
        properties={"sector": "research"},
        projection_envelope=envelope,
    )
    session.flush()
    add_contribution(
        session,
        project=project,
        entity_id=ada.id,
        entity_type="person",
        entity_name="Ada Lovelace",
        locator={"row": 1},
    )
    add_contribution(
        session,
        project=project,
        entity_id=lab.id,
        entity_type="organization",
        entity_name="Lovelace Lab",
        locator={"row": 1},
    )
    add_contribution(
        session,
        project=project,
        entity_id=grace.id,
        entity_type="person",
        entity_name="Grace Hopper",
        locator={"row": 2},
    )
    add_contribution(
        session,
        project=project,
        entity_id=lab.id,
        entity_type="organization",
        entity_name="Lovelace Lab",
        locator={"row": 2},
    )
    session.flush()
    return ada, grace, lab


def add_contribution(
    session: Session,
    *,
    project: Project,
    entity_id: uuid.UUID,
    entity_type: str,
    entity_name: str,
    locator: dict,
) -> None:
    session.add(
        OntologyEntityContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=project.id,
            source_locator=locator,
            contribution_key=f"{entity_id}:{locator}",
            extractor_id="test",
            entity_type=entity_type,
            entity_name=entity_name,
            canonical_entity_id=entity_id,
            status="projected",
            write_scope="test_entity_projector",
        )
    )


def enable_works_at_inference(
    session: Session,
    project: Project,
    *,
    policy: dict | None = None,
):
    seed_entity_types(session, project)
    return create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="works_at",
        display_name="Works at",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_one",
        inference_enabled=True,
        inference_policy=policy
        or {
            "candidate_limit": 2,
            "endpoint_limit": 10,
            "confidence_threshold": 0.7,
            "evidence_properties": ["role", "sector"],
        },
    )
