"""``network_graph_projection_edges.evidence_class`` classifies by evidence.

The column exists so a renderer can draw an LLM's guess at a supply link
differently from a link with a contract row behind it. That is only worth
anything if every writer agrees, so this module pins the rule against real
contribution rows from the real projectors, and then pins the migration
backfill against a fresh materialization over the same fixture.

The split is model inference vs everything traceable, NOT document vs human.
A tabular join and a named operator's manual assertion are both source-backed,
because in each case there is a cell or a review record an analyst can open.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.network.projections.evidence import (
    EVIDENCE_CLASS_MODEL_INFERRED,
    EVIDENCE_CLASS_SOURCE_BACKED,
    MODEL_INFERRED_PREDICATE_SQL,
)
from backend.core.network.projections.materialization import (
    materialize_network_graph_projection,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjectionEdge,
)
from backend.modules.ontology.document_projectors.relationship import (
    document_relationship_projector_id,
)
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_PROJECTOR_ID,
)
from backend.modules.ontology.inferred_relationships.proposals import (
    inferred_relationship_projector_id,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[4]
MIGRATION_PATH = REPO_ROOT / "backend" / "migrations" / "versions" / "0406_geo_projection_space.py"


def _entity(project: Project, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        mention_count=2,
    )


def _relationship(
    project: Project,
    source: Entity,
    target: Entity,
    properties: dict[str, Any],
) -> EntityRelationship:
    return EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="supplies",
        review_status="accepted",
        properties=properties,
    )


def _contribution(
    project: Project,
    relationship: EntityRelationship,
    projector_id: str,
) -> OntologyRelationshipContribution:
    return OntologyRelationshipContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        relationship_id=relationship.id,
        projector_id=projector_id,
        source_asset_kind="document",
        source_asset_id=uuid.uuid4(),
        contribution_key=str(uuid.uuid4()),
        relationship_type="supplies",
        from_entity_id=relationship.from_entity_id,
        to_entity_id=relationship.to_entity_id,
        status="active",
        polarity="asserted",
        evidence_locator=f"ev:{uuid.uuid4()}",
        source_locator=f"src:{uuid.uuid4()}",
    )


def _seed_five_evidence_cases(
    session: Session,
    project: Project,
) -> dict[str, EntityRelationship]:
    """One relationship per evidence case, with its real contribution rows."""

    names = ("Prime", "Tier One", "Tier Two", "Foundry", "Depot", "Refinery")
    entities = [_entity(project, name) for name in names]
    session.add_all(entities)
    session.flush()
    prime, tier_one, tier_two, foundry, depot, refinery = entities

    relationship_type_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    document_id = uuid.uuid4()

    # 1. The model proposed it and a human accepted it. Accepting an inferred
    #    proposal is the normal inference path, and the accept writes the
    #    proposal's own projector id, so this is the case that would silently
    #    read as source-backed without the proposer exclusion.
    accepted_inference = _relationship(project, prime, tier_one, {"_inferred": True})
    # 2. A document projector declared it.
    document_extracted = _relationship(project, prime, tier_two, {})
    # 3. A tabular mapping join produced it.
    tabular_join = _relationship(project, prime, foundry, {})
    # 4. A named operator asserted it by hand.
    manual_assertion = _relationship(project, prime, depot, {})
    # 5. The model proposed it AND a document later corroborated it. The
    #    ``_inferred`` marker is never stripped, so only the anti-EXISTS can
    #    upgrade this one.
    inferred_then_corroborated = _relationship(project, prime, refinery, {"_inferred": True})
    relationships = {
        "accepted_inference": accepted_inference,
        "document_extracted": document_extracted,
        "tabular_join": tabular_join,
        "manual_assertion": manual_assertion,
        "inferred_then_corroborated": inferred_then_corroborated,
    }
    session.add_all(list(relationships.values()))
    session.flush()

    session.add_all(
        [
            _contribution(
                project,
                accepted_inference,
                inferred_relationship_projector_id(relationship_type_id),
            ),
            # The reviewer's own decision row rides alongside the proposal's,
            # and it must not launder the inference into evidence either.
            _contribution(project, accepted_inference, GRAPH_FACT_REVIEW_PROJECTOR_ID),
            _contribution(
                project,
                document_extracted,
                document_relationship_projector_id(document_id),
            ),
            _contribution(
                project,
                tabular_join,
                tabular_relationship_projector_id(mapping_id),
            ),
            _contribution(project, manual_assertion, GRAPH_FACT_MANUAL_PROJECTOR_ID),
            _contribution(
                project,
                inferred_then_corroborated,
                inferred_relationship_projector_id(relationship_type_id),
            ),
            _contribution(
                project,
                inferred_then_corroborated,
                document_relationship_projector_id(document_id),
            ),
        ]
    )
    session.flush()
    return relationships


def _projected_evidence_classes(
    session: Session,
    projection_id: uuid.UUID,
) -> dict[uuid.UUID, int]:
    return {
        edge.relationship_id: edge.evidence_class
        for edge in session.exec(
            select(NetworkGraphProjectionEdge).where(
                NetworkGraphProjectionEdge.projection_id == projection_id
            )
        ).all()
        if edge.relationship_id is not None
    }


def test_evidence_class_separates_model_inference_from_traceable_evidence(
    db_session: Session,
    project: Project,
) -> None:
    relationships = _seed_five_evidence_cases(db_session, project)

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()

    classes = _projected_evidence_classes(db_session, projection.id)

    assert classes[relationships["accepted_inference"].id] == EVIDENCE_CLASS_MODEL_INFERRED, (
        "accepting a model proposal is still model inference"
    )
    assert classes[relationships["document_extracted"].id] == EVIDENCE_CLASS_SOURCE_BACKED
    assert classes[relationships["tabular_join"].id] == EVIDENCE_CLASS_SOURCE_BACKED
    assert classes[relationships["manual_assertion"].id] == EVIDENCE_CLASS_SOURCE_BACKED
    assert (
        classes[relationships["inferred_then_corroborated"].id] == EVIDENCE_CLASS_SOURCE_BACKED
    ), "corroboration must upgrade an edge the model first proposed"


def test_retracted_corroboration_falls_back_to_model_inferred(
    db_session: Session,
    project: Project,
) -> None:
    """A superseded contribution is not evidence, so the upgrade is reversible."""

    relationships = _seed_five_evidence_cases(db_session, project)
    corroborated = relationships["inferred_then_corroborated"]

    contributions = db_session.exec(
        select(OntologyRelationshipContribution).where(
            OntologyRelationshipContribution.relationship_id == corroborated.id
        )
    ).all()
    for contribution in contributions:
        if contribution.projector_id != GRAPH_FACT_REVIEW_PROJECTOR_ID and not str(
            contribution.projector_id
        ).startswith("inferred_relationship_proposer:"):
            contribution.status = "superseded"
            db_session.add(contribution)
    db_session.flush()

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()

    classes = _projected_evidence_classes(db_session, projection.id)
    assert classes[corroborated.id] == EVIDENCE_CLASS_MODEL_INFERRED


def test_migration_backfill_agrees_with_a_fresh_materialization(
    db_session: Session,
    project: Project,
) -> None:
    """0406's backfill and the materializer must classify row for row alike.

    They read different row sources: the backfill joins projected edges back
    to ``entity_relationships``, the materializer evaluates the predicate in
    the relationship stage table. Replaying the rule over the backfill's row
    source, against freshly materialized edges, is the only check that catches
    those two readings drifting apart -- and it stays worth running now that
    both sides read one predicate, because agreeing on the TEXT of a predicate
    is not the same as agreeing on the rows it selects.
    """

    _seed_five_evidence_cases(db_session, project)

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.flush()

    disagreements = db_session.execute(
        text(
            f"""
            SELECT count(*)
              FROM network_graph_projection_edges edge
              JOIN entity_relationships rel ON rel.id = edge.relationship_id
             WHERE edge.projection_id = :projection_id
               AND edge.evidence_class <> (
                   CASE WHEN {MODEL_INFERRED_PREDICATE_SQL} THEN 0 ELSE 1 END
               )
            """
        ),
        {
            "projection_id": projection.id,
            "project_id": project.id,
            "tenant_id": project.tenant_id,
        },
    ).scalar_one()

    assert disagreements == 0
    edge_count = db_session.execute(
        text(
            "SELECT count(*) FROM network_graph_projection_edges "
            "WHERE projection_id = :projection_id"
        ),
        {"projection_id": projection.id},
    ).scalar_one()
    assert edge_count == 5, "the fixture must actually reach the projection"


def test_the_migration_backfill_builds_its_predicate_from_the_shared_rule() -> None:
    """The migration must not carry its own transcription of the rule.

    It used to, guarded by a string-equality check here. Two copies agree only
    until someone edits one, and the failure is silent: a fleet where edges
    written before the change and edges written after it are classified by
    different rules, with nothing to fail. The migration now imports
    ``MODEL_INFERRED_PREDICATE_SQL`` function-locally at backfill time, so the
    statement it executes CONTAINS the shared rule by construction.
    """

    spec = importlib.util.spec_from_file_location("m0406_predicate", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert not hasattr(migration, "_MODEL_INFERRED_PREDICATE")
    assert MODEL_INFERRED_PREDICATE_SQL in migration._backfill_batch_sql()
