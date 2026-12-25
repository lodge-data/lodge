"""Purge includes orphan bundles and permits reviewed residual-output repair."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.purge.mapping import purge_tabular_mapping_outputs
from backend.models.base import utcnow
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology_purge import TabularOntologyMappingPurgeRun
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.ontology.tabular_mapping.purge_runs import enqueue_mapping_purge_run
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("foreign_scope", ["mapping_id", "tenant_id", "project_id", "branch"])
def test_reviewed_retry_removes_only_owned_orphan_bundles(
    db_session: Session, project: Project, foreign_scope: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="thing", identity_columns=["id"]
    )
    mapping.status = "purged"
    db_session.add(mapping)
    value = new_relationship_bundle_value(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        mapping_id=mapping.id,
        projection_run_id=None,
        relationship_projection_run_id=None,
        source_entity_id=uuid.uuid4(),
        row_key="orphan",
    )
    append_relationship_bundle_observation(
        value,
        relationship_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        evidence_id=uuid.uuid4(),
        mapping_ordinal=0,
        valid_from=None,
        valid_to=None,
    )
    owned = TabularRelationshipBundle(**value)
    foreign_value = {**value, "bundle_id": uuid.uuid4(), "row_key": "foreign"}
    if foreign_scope == "branch":
        branch = ProjectBranch(project_id=project.id, name="Other", clock_at=utcnow())
        db_session.add(branch)
        db_session.flush()
        foreign_value["branch_scope_id"] = foreign_value["project_branch_id"] = branch.id
    elif foreign_scope == "mapping_id":
        _, other = source_mapping(db_session, project, entity_type="other", identity_columns=["id"])
        foreign_value[foreign_scope] = other.id
    elif foreign_scope == "project_id":
        other_project = Project(
            name="Other", tenant_id=project.tenant_id, owner_id=project.owner_id
        )
        db_session.add(other_project)
        db_session.flush()
        foreign_value[foreign_scope] = other_project.id
    else:
        foreign_value[foreign_scope] = None
    foreign = TabularRelationshipBundle(**foreign_value)
    owned_key = (owned.branch_scope_id, owned.bundle_id)
    # Seed independently scoped physical evidence, without the ORM's ambient write scope.
    db_session.connection().execute(
        TabularRelationshipBundle.__table__.insert(), [owned.model_dump(), foreign.model_dump()]
    )
    db_session.commit()
    preview_counts = purge_tabular_mapping_outputs(
        db_session, mapping=mapping, tenant_id=project.tenant_id, actor_id=None, dry_run=True
    )
    assert preview_counts.relationship_bundles == 1
    assert preview_counts.relationship_contributions == 0  # No live source contribution.
    with monkeypatch.context() as blocked:
        # Fault injection: an all-locked SKIP LOCKED page returns no deleted rows.
        blocked.setattr(
            "backend.core.ontology.purge.mapping_bundles.delete_stale_relationship_bundles",
            lambda *_args, **_kwargs: 0,
        )
        with pytest.raises(RuntimeError, match="bundles remain locked"):
            purge_tabular_mapping_outputs(
                db_session,
                mapping=mapping,
                tenant_id=project.tenant_id,
                actor_id=None,
                dry_run=False,
            )
        db_session.rollback()
    preview = TabularOntologyMappingPurgeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        mapping_name=mapping.name,
        dry_run=True,
        status="completed",
        stage="completed",
        completed_at=utcnow(),
        counts=preview_counts.to_payload(),
    )
    db_session.add(preview)
    db_session.flush()
    queued = enqueue_mapping_purge_run(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=False,
        confirm_mapping_name=mapping.name,
        preview_run_id=preview.id,
    )
    assert queued.preview_run_id == preview.id
    progress = []
    actual = purge_tabular_mapping_outputs(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=False,
        progress_callback=lambda stage, counts: progress.append((stage, counts)),
    )
    db_session.commit()
    assert actual == preview_counts
    assert db_session.get(TabularRelationshipBundle, owned_key) is None
    # Inspect the physical row directly, including the deliberately different branch.
    assert (
        db_session.scalar(
            text("SELECT count(*) FROM tabular_relationship_bundles WHERE bundle_id=:id"),
            {"id": foreign.bundle_id},
        )
        == 1
    )
    assert any(stage == "deleting_relationships" for stage, _ in progress)


def test_already_empty_purge_is_not_requeued(db_session: Session, project: Project) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="thing", identity_columns=["id"]
    )
    mapping.status = "purged"
    db_session.add(mapping)
    db_session.flush()
    preview = TabularOntologyMappingPurgeRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        mapping_name=mapping.name,
        dry_run=True,
        status="completed",
        completed_at=utcnow(),
        counts={"relationship_bundles": 0},
    )
    db_session.add(preview)
    db_session.flush()
    with pytest.raises(ValueError, match="already been purged"):
        enqueue_mapping_purge_run(
            db_session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            actor_id=None,
            dry_run=False,
            confirm_mapping_name=mapping.name,
            preview_run_id=preview.id,
        )
