"""Logical graph and evidence parity across published observation chunks."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, text, update

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_publisher import (
    finalize_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_staging import (
    stage_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.tests.integration.ontology.test_relationship_bundle_publisher import _run

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("on_branch", [False, True])
def test_chunked_graph_folds_edge_and_preserves_every_evidence_locator(
    db_session, project, on_branch
):
    branch_id = None
    if on_branch:
        branch = ProjectBranch(
            tenant_id=project.tenant_id, project_id=project.id, name="reader-test"
        )
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    with selected_branch_scope(branch_id):
        run = _run(db_session, project)
        run.project_branch_id = branch_id
        mapping = db_session.get(TabularOntologyMapping, run.mapping_id)
        mapping.project_branch_id = branch_id
        mapping.mapping_config = {
            **mapping.mapping_config,
            "relationship_mappings": [
                {"relationship_type": "plays", "source_columns": ["home_player"]},
                {"relationship_type": "plays", "source_columns": ["away_player"]},
            ],
        }
        source, target = [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch_id,
                entity_type="player",
                canonical_name=name,
            )
            for name in ("source", "target")
        ]
        projection = OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            source_asset_kind="datatable",
            source_asset_id=run.datatable_id,
            projector_id="tabular_relationship_join",
            write_scope="test",
            status="completed",
        )
        db_session.add_all([mapping, source, target, projection])
        db_session.flush()
        contribution = EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=run.datatable_id,
            mapping_id=run.mapping_id,
            materialization_run_id=run.id,
            entity_id=source.id,
            row_key="source-row",
            projection_run_id=projection.id,
            source_asset_kind="datatable",
            source_asset_id=run.datatable_id,
            identity_values={"source_id": "source"},
        )
        db_session.add(contribution)
        db_session.flush()
        bundle = new_relationship_bundle_value(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            mapping_id=run.mapping_id,
            projection_run_id=projection.id,
            relationship_projection_run_id=projection.id,
            source_entity_id=source.id,
            row_key="source-row",
        )
        edge_id = uuid.uuid4()
        expected = {}
        for index in range(5001):
            evidence_id = uuid.UUID(int=index + 1)
            ordinal = 0 if index < 5000 else 1
            expected[evidence_id] = "home_player" if ordinal == 0 else "away_player"
            append_relationship_bundle_observation(
                bundle,
                relationship_id=edge_id,
                target_entity_id=target.id,
                evidence_id=evidence_id,
                mapping_ordinal=ordinal,
                valid_from=datetime(2026, 1, 1, tzinfo=UTC) if index < 5000 else None,
                valid_to=datetime(2026, 2, 1, tzinfo=UTC) if index < 5000 else None,
            )
        scratch = RunScratch(db_session, run_id=run.id)
        stage_relationship_bundle_observations(
            db_session,
            [bundle],
            run_id=run.id,
            generation=scratch.generation,
        )
        finalize_relationship_bundle_observations(
            db_session,
            run_id=run.id,
            generation=scratch.generation,
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            mapping_id=run.mapping_id,
        )
        edges = db_session.execute(
            text(
                "SELECT id, from_entity_id, to_entity_id, relationship_type, valid_from, valid_to "
                "FROM ontology_relationship_edges WHERE project_id=:project_id AND id=:edge_id"
            ),
            {"project_id": project.id, "edge_id": edge_id},
        ).all()
        assert edges == [(edge_id, source.id, target.id, "plays", None, None)]
        evidence = db_session.execute(
            text(
                "SELECT id, relationship_id, from_entity_id, to_entity_id, evidence_locator, "
                "source_asset_id FROM ontology_relationship_evidence "
                "WHERE project_id=:project_id AND relationship_id=:edge_id"
            ),
            {"project_id": project.id, "edge_id": edge_id},
        ).all()
        assert len(evidence) == len(expected)
        assert {row.id: row.evidence_locator["cell"]["column"] for row in evidence} == expected
        assert all(
            row.relationship_id == edge_id
            and row.from_entity_id == source.id
            and row.to_entity_id == target.id
            and row.source_asset_id == run.datatable_id
            and row.evidence_locator["row_key"] == "source-row"
            and row.evidence_locator["identity"] == {"source_id": "source"}
            for row in evidence
        )
        other_project = Project(
            tenant_id=project.tenant_id, name="Other endpoint scope", owner_id=project.owner_id
        )
        db_session.add(other_project)
        db_session.flush()
        db_session.execute(
            update(Entity).where(Entity.id == target.id).values(project_id=other_project.id)
        )
        endpoint_count = text(
            "SELECT count(*) FROM ontology_relationship_edges "
            "WHERE project_id=:project_id AND id=:edge_id"
        )
        assert (
            db_session.execute(
                endpoint_count, {"project_id": project.id, "edge_id": edge_id}
            ).scalar_one()
            == 0
        )
        db_session.execute(delete(Entity).where(Entity.id == target.id))
        assert (
            db_session.execute(
                endpoint_count, {"project_id": project.id, "edge_id": edge_id}
            ).scalar_one()
            == 0
        )
