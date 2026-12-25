"""Sacred storage boundaries for project branches."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
)
from backend.core.ontology.branch_scope import (
    project_branch_scope as branch_scope,
)
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.assets.edges import AssetEdge
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION, EntityEmbedding
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionCheckpoint,
)
from backend.models.knowledge.entity_resolution_decisions import (
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityIdentifierClaim,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
    IdentityNamespace,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    _blocked_candidate_pairs_from_db,
)
from backend.modules.ontology.identity_resolution.decisions.decisions import (
    _write_candidate_decisions,
)
from backend.tests.integration.branches.branch_merge_helpers import commit_kinds, merge
from backend.tests.integration.branches.branch_merge_helpers import data_table as _table

pytestmark = [pytest.mark.contract, pytest.mark.integration]


def test_main_branch_and_sibling_storage_are_isolated_fail_closed(
    db_session: Session,
    project: Project,
) -> None:
    branch_a = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Branch A",
        clock_at=datetime.now(timezone.utc),
    )
    branch_b = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Branch B",
        clock_at=datetime.now(timezone.utc),
    )
    main_table = _table(project, "Main table")
    source = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="Source data",
        source_path="source.csv",
        mime_type="text/csv",
    )
    main_edge = AssetEdge(
        tenant_id=project.tenant_id,
        upstream_kind="document",
        upstream_id=source.id,
        downstream_kind="datatable",
        downstream_id=main_table.id,
        edge_type="produces",
    )
    db_session.add_all((branch_a, branch_b, main_table, source))
    db_session.flush()
    db_session.add(main_edge)
    db_session.flush()

    with branch_scope(branch_a.id):
        table_a = _table(project, "Branch A table")
        edge_a = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=main_table.id,
            downstream_kind="datatable",
            downstream_id=table_a.id,
            edge_type="produces",
        )
        db_session.add(table_a)
        db_session.flush()
        db_session.add(edge_a)
        db_session.flush()
        assert table_a.project_branch_id == branch_a.id
        assert edge_a.project_branch_id == branch_a.id

    with branch_scope(branch_b.id):
        table_b = _table(project, "Branch B table")
        db_session.add(table_b)
        db_session.flush()
        assert table_b.project_branch_id == branch_b.id

    main_table_id = main_table.id
    table_a_id = table_a.id
    table_b_id = table_b.id
    edge_a_id = edge_a.id
    main_edge_id = main_edge.id
    branch_a_id = branch_a.id
    db_session.commit()
    db_session.expire_all()

    assert set(db_session.exec(select(DataTable.id)).all()) == {main_table_id}
    assert set(db_session.exec(select(AssetEdge.id)).all()) == {main_edge_id}

    with branch_scope(branch_a_id):
        assert set(db_session.exec(select(DataTable.id)).all()) == {
            main_table_id,
            table_a_id,
        }
        assert set(db_session.exec(select(AssetEdge.id)).all()) == {edge_a_id}
        changes = list(
            db_session.exec(
                select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch_a_id)
            ).all()
        )
        assert {(change.resource_kind, change.resource_id) for change in changes} >= {
            ("datatable", table_a_id)
        }

    with branch_scope(branch_b.id):
        assert set(db_session.exec(select(DataTable.id)).all()) == {
            main_table_id,
            table_b_id,
        }
        assert not db_session.exec(select(AssetEdge.id).where(col(AssetEdge.id) == edge_a_id)).all()

    with branch_scope(branch_a_id):
        inherited = db_session.exec(select(DataTable).where(DataTable.id == main_table_id)).one()
        # The rail now fires at the assignment rather than at flush, so an
        # operation cannot do an hour of work before learning it was refused.
        with pytest.raises(BranchScopeViolation, match="cannot mutate a Main resource"):
            inherited.display_name = "Attempted leak"
        db_session.flush()
    db_session.rollback()

    stored_name = db_session.exec(
        select(DataTable.display_name).where(DataTable.id == main_table_id)
    ).one()
    assert stored_name == "Main table"


def test_resolution_cache_and_runtime_records_are_branch_namespaced(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Resolution experiment",
        clock_at=datetime.now(timezone.utc),
    )
    main_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Main person",
        source_locator={"source": "main"},
    )
    main_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
    )
    db_session.add_all((branch, main_entity, main_contract))
    db_session.flush()
    main_embedding = EntityEmbedding(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=main_entity.id,
        entity_type_name="person",
        model_version="contract-test",
        rendered_hash="main",
        embedding=[0.0] * EMBEDDING_DIMENSION,
    )
    main_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=main_contract.id,
        contract_version=1,
        entity_type_name="person",
        status="completed",
    )
    db_session.add_all((main_embedding, main_run))
    db_session.flush()
    main_checkpoint = EntityResolutionCheckpoint(
        tenant_id=project.tenant_id,
        project_id=project.id,
        producer_run_id=main_run.id,
        checkpoint_kind="scoring",
        input_digest="same-input",
        artifact_key="resolution/main",
        artifact_sha256="a" * 64,
        row_count=1,
        completed_at=datetime.now(timezone.utc),
    )
    db_session.add(main_checkpoint)
    db_session.flush()

    with branch_scope(branch.id):
        branch_entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Branch person",
            source_locator={"source": "branch"},
        )
        branch_run = EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=main_contract.id,
            contract_version=1,
            entity_type_name="person",
            status="completed",
        )
        db_session.add_all((branch_entity, branch_run))
        db_session.flush()
        branch_embedding = EntityEmbedding(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=branch_entity.id,
            entity_type_name="person",
            model_version="contract-test",
            rendered_hash="branch",
            embedding=[1.0] * EMBEDDING_DIMENSION,
        )
        branch_checkpoint = EntityResolutionCheckpoint(
            tenant_id=project.tenant_id,
            project_id=project.id,
            producer_run_id=branch_run.id,
            checkpoint_kind="scoring",
            input_digest="same-input",
            artifact_key="resolution/branch",
            artifact_sha256="b" * 64,
            row_count=1,
            completed_at=datetime.now(timezone.utc),
        )
        db_session.add_all((branch_embedding, branch_checkpoint))
        db_session.flush()
        assert branch_embedding.project_branch_id == branch.id
        assert branch_run.project_branch_id == branch.id
        assert branch_checkpoint.project_branch_id == branch.id

    branch_id = branch.id
    main_embedding_id = main_embedding.id
    branch_embedding_id = branch_embedding.id
    main_run_id = main_run.id
    branch_run_id = branch_run.id
    main_checkpoint_id = main_checkpoint.id
    branch_checkpoint_id = branch_checkpoint.id
    db_session.commit()

    assert set(db_session.exec(select(EntityEmbedding.id)).all()) == {main_embedding_id}
    assert set(db_session.exec(select(EntityResolutionRun.id)).all()) == {main_run_id}
    assert set(db_session.exec(select(EntityResolutionCheckpoint.id)).all()) == {main_checkpoint_id}
    with branch_scope(branch_id):
        assert set(db_session.exec(select(EntityEmbedding.id)).all()) == {
            main_embedding_id,
            branch_embedding_id,
        }
        assert set(db_session.exec(select(EntityResolutionRun.id)).all()) == {branch_run_id}
        assert set(db_session.exec(select(EntityResolutionCheckpoint.id)).all()) == {
            branch_checkpoint_id
        }


def test_raw_resolution_blocking_never_pairs_sibling_branch_entities(
    db_session: Session,
    project: Project,
) -> None:
    branch_a = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Candidate branch A",
        clock_at=datetime.now(timezone.utc),
    )
    branch_b = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Candidate branch B",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add_all((branch_a, branch_b))
    db_session.flush()
    with branch_scope(branch_a.id):
        first_a = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Shared branch name",
        )
        second_a = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Shared branch name",
        )
        db_session.add_all((first_a, second_a))
        db_session.flush()
    with branch_scope(branch_b.id):
        sibling = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Shared branch name",
        )
        db_session.add(sibling)
        db_session.flush()

    with branch_scope(branch_a.id):
        result = _blocked_candidate_pairs_from_db(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            weak_namespaces=set(),
            max_block_size=10,
            max_candidate_pairs=10,
        )

    assert set(result.entity_ids) == {first_a.id, second_a.id}
    assert sibling.id not in result.entity_ids


def test_bulk_resolution_decision_write_stays_in_its_branch(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Decision branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    with branch_scope(branch.id):
        source = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Decision source",
        )
        candidate_entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Decision candidate",
        )
        contract = EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
        )
        db_session.add_all((source, candidate_entity, contract))
        db_session.flush()
        run = EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="person",
            status="running",
        )
        db_session.add(run)
        db_session.flush()
        candidate = EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="person",
            pair_key=":".join(sorted((str(source.id), str(candidate_entity.id)))),
            source_entity_id=source.id,
            candidate_entity_id=candidate_entity.id,
            source_kind="contract_test",
            score=0.5,
            action=RESOLUTION_CANDIDATE_REVIEW,
            explanation="Needs review.",
            evidence={"outcome": "insufficient_context"},
        )
        db_session.add(candidate)
        db_session.flush()
        assert (
            _write_candidate_decisions(
                db_session,
                run=run,
                candidates=[candidate],
                actor_id=None,
                apply_auto_merge=False,
            )
            == 1
        )
        branch_decision_ids = set(db_session.exec(select(EntityResolutionDecision.id)).all())
        assert len(branch_decision_ids) == 1

    db_session.commit()
    assert not db_session.exec(select(EntityResolutionDecision.id)).all()
    with branch_scope(branch.id):
        assert set(db_session.exec(select(EntityResolutionDecision.id)).all()) == (
            branch_decision_ids
        )


def test_committed_entity_cache_and_identifier_facts_promote_together(
    db_session: Session,
    project: Project,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Entity facts branch",
        clock_at=datetime.now(timezone.utc),
    )
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name=f"branch-test-{uuid.uuid4()}",
        display_name="Branch test identifier",
    )
    db_session.add_all((branch, namespace))
    db_session.flush()
    with branch_scope(branch.id):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Committed entity facts",
            source_locator={"url": "https://example.test/committed-entity-facts"},
        )
        db_session.add(entity)
        db_session.flush()
        claim = EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="person",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="athlete-1",
            normalized_value="athlete-1",
        )
        embedding = EntityEmbedding(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="person",
            model_version="contract-test",
            rendered_hash="branch-fact",
            embedding=[1.0] * EMBEDDING_DIMENSION,
        )
        # Placement is a derived sidecar with the same singleton-per-scope
        # contract as property values: a branch that positioned an entity has
        # to land that position on Main, or the merged map silently loses it.
        geo_position = EntityGeoPosition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            binding_kind="lat_lon",
            placement_status="placed",
            lon=-89.4,
            lat=43.07,
            min_lon=-89.4,
            min_lat=43.07,
            max_lon=-89.4,
            max_lat=43.07,
            source_property_names={"lat": "latitude", "lon": "longitude"},
        )
        db_session.add_all((claim, embedding, geo_position))
        db_session.flush()
    commit_kinds(db_session, branch, {"entity"})
    report = merge(db_session, branch)

    assert report["promoted"] == {"entity": 1}
    assert db_session.exec(select(EntityIdentifierClaim.id)).all() == [claim.id]
    assert db_session.exec(select(EntityEmbedding.id)).all() == [embedding.id]
    promoted_position = db_session.exec(
        select(EntityGeoPosition).where(EntityGeoPosition.id == geo_position.id)
    ).one()
    assert is_main_owned(promoted_position, db_session)
    assert promoted_position.entity_id == entity.id
