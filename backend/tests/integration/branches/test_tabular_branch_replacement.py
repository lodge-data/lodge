"""A branch replacement must reuse inherited entities and preserve their reviews."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
    promote_pending_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization import existing_entities
from backend.modules.ontology.tabular_mapping.replacement import visible_mapping
from backend.modules.project_branches.branch_checks_global import open_branch_runs
from backend.tests.acceptance.branches.scenario import merge
from backend.tests.integration.branches.branch_merge_helpers import commit_everything
from backend.tests.integration.network.test_tabular_cross_table_mapping_replacement import (
    _approve,
    _declare_review_note,
    _materialize,
    _possession_config,
    _possession_table,
    _possessions,
    _row,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _patch_rows,
    _seed_ontology,
)


@pytest.mark.usefixtures("acting_admin")
def test_branch_cross_table_replacement_reuses_reviewed_entities(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
) -> None:
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["possession"]
    )
    old_table = _possession_table(db_session, project, "Original predictions")
    new_table = _possession_table(db_session, project, "Updated predictions")
    third_table = _possession_table(db_session, project, "Competing predictions")
    supporting_table = _possession_table(db_session, project, "Independent source")
    old_mapping = _approve(db_session, project, old_table, _possession_config(old_table))
    supporting_mapping = _approve(
        db_session, project, supporting_table, _possession_config(supporting_table)
    )
    _patch_rows(
        monkeypatch,
        {
            old_table.id: [
                _row("p1", "make", "v1"),
                _row("p2", "miss", "v1"),
                _row("p3", "make", "v1"),
                _row("p4", "miss", "v1"),
            ]
        },
    )
    _materialize(db_session, project, old_mapping, old_table)
    original = _possessions(db_session, project)
    old_contribution = db_session.scalars(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.entity_id) == original["p3"].id
        )
    ).one()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=supporting_table.id,
            mapping_id=supporting_mapping.id,
            materialization_run_id=old_contribution.materialization_run_id,
            entity_id=original["p3"].id,
            row_key="independent-p3",
        )
    )
    _declare_review_note(db_session, project, "possession")
    response = admin_client.patch(
        f"/api/ontology/entities/{original['p1'].id}/profile",
        json={"properties": {"review_note": "Verified on film"}},
    )
    assert response.status_code == 200, response.text
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Replacement")
    db_session.add(branch)
    db_session.commit()
    old_mapping_id, branch_id = old_mapping.id, branch.id

    with project_branch_scope(branch_id):
        reviewed_removed = ensure_branch_entity(db_session, original["p2"])
        reviewed_removed.properties = {
            **reviewed_removed.properties,
            "review_note": "Retain this review",
        }
        db_session.add(reviewed_removed)
        db_session.flush()
        new_mapping = _approve(
            db_session,
            project,
            new_table,
            _possession_config(new_table, replaces_mapping_id=str(old_mapping_id)),
        )
        assert visible_mapping(db_session, old_mapping_id, tenant_id=uuid.uuid4()) is None
        lookups: list[uuid.UUID] = []
        original_lookup = existing_entities.visible_mapping

        def count_owner_lookup(session, mapping_id, *, tenant_id):
            lookups.append(mapping_id)
            return original_lookup(session, mapping_id, tenant_id=tenant_id)

        monkeypatch.setattr(existing_entities, "visible_mapping", count_owner_lookup)
        _patch_rows(
            monkeypatch, {new_table.id: [_row("p1", "foul", "v2"), _row("p4", "make", "v2")]}
        )
        _materialize(db_session, project, new_mapping, new_table)
        assert lookups.count(old_mapping_id) == 1
        with pytest.raises(MappingValidationError, match="already replaced"):
            _approve(
                db_session,
                project,
                third_table,
                _possession_config(third_table, replaces_mapping_id=str(old_mapping_id)),
            )
        _materialize(db_session, project, new_mapping, new_table)
        db_session.commit()
        db_session.expire_all()
        visible = db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.entity_type) == "possession",
                col(Entity.archived_at).is_(None),
                branch_scope_clause(Entity),
            )
        ).all()
        by_key = {e.properties["_tabular"]["identity"]["possession_key"]: e for e in visible}
        assert set(by_key) == {"p1", "p3", "p4"}
        assert by_key["p1"].properties["review_note"] == "Verified on film"
        assert by_key["p1"].properties["model_version"] == "v2"
        assert by_key["p1"].properties["outcome"] == "foul"
        archived = db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.entity_type) == "possession",
                col(Entity.archived_at).is_not(None),
                branch_scope_clause(Entity),
            )
        ).all()
        assert len(archived) == 1
        assert archived[0].properties["review_note"] == "Retain this review"

    db_session.expire_all()
    main = _possessions(db_session, project)
    assert main["p1"].id == original["p1"].id
    assert main["p1"].properties["model_version"] == "v1"
    assert main["p2"].archived_at is None

    with project_branch_scope(branch_id):
        monkeypatch.setattr(
            "backend.modules.ontology.identity_resolution.runs.run_maintenance."
            "maintain_committed_identity_resolution_run_tables",
            lambda _session: None,
        )
        run_id = promote_pending_resolution_run(
            db_session, project_id=project.id, entity_type_name="possession"
        )
        if run_id is not None:
            execute_queued_resolution_run(db_session, run_id=run_id)
        assert not open_branch_runs(db_session)
        commit_everything(db_session, branch)
    merge(admin_client, db_session, SimpleNamespace(branch=branch))
    db_session.expire_all()
    merged = db_session.scalars(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.entity_type) == "possession",
            branch_scope_clause(Entity),
        )
    ).all()
    merged_by_key = {e.properties["_tabular"]["identity"]["possession_key"]: e for e in merged}
    assert set(merged_by_key) == {"p1", "p2", "p3", "p4"}
    assert merged_by_key["p1"].id == original["p1"].id
    assert merged_by_key["p1"].properties["review_note"] == "Verified on film"
    assert merged_by_key["p1"].properties["model_version"] == "v2"
    assert merged_by_key["p2"].archived_at is not None
    assert merged_by_key["p2"].properties["review_note"] == "Retain this review"
    assert merged_by_key["p3"].archived_at is None
