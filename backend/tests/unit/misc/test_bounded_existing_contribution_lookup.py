"""Database coverage for bounded history lookups and branch-first selection."""

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    lookup_existing_contributions,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


@pytest.mark.parametrize("selected_branch", [False, True])
def test_bounded_lookup_matches_full_lookup_with_history_and_branch_fallback(
    db_session: Session, project: Project, selected_branch: bool
) -> None:
    table, mapping = source_mapping(
        db_session, project, entity_type="publication", identity_columns=["doi"]
    )
    branches = [
        ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name=name)
        for name in ["selected", "other"]
    ]
    db_session.add_all(branches)
    db_session.flush()
    now = utcnow()
    expected_main = {}
    expected_branch = {}

    def add(scope, key, ordinal, kind="publication", age=0):
        with project_branch_scope(scope):
            entity = Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type=kind,
                canonical_name=f"{key}-{ordinal}",
            )
            run = TabularOntologyMaterializationRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                schema_fingerprint="test",
                status="completed",
            )
            db_session.add_all([entity, run])
            db_session.flush()
            contribution = EntityTabularContribution(
                id=uuid.UUID(int=ordinal),
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                entity_id=entity.id,
                row_key=key,
                identity_values={},
                updated_at=now - timedelta(days=age),
            )
            db_session.add(contribution)
            db_session.flush()
            return contribution.id

    # Multiple physical observations and a newer wrong-type row must not
    # change the chosen latest matching contribution or its tie-breaker.
    for ordinal in range(1, 21):
        expected_main["history"] = add(None, "history", ordinal)
    add(None, "history", 21, kind="different", age=-1)
    expected_main["fallback"] = add(None, "fallback", 22)
    expected_branch.update(expected_main)
    expected_branch["history"] = add(branches[0].id, "history", 23, age=5)
    add(branches[1].id, "history", 24, age=-2)
    add(branches[1].id, "hidden", 25)

    scope = branches[0].id if selected_branch else None
    with project_branch_scope(scope):
        kwargs = dict(
            datatable_id=table.id,
            entity_types={"publication"},
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        full = lookup_existing_contributions(db_session, **kwargs)
        bounded = lookup_existing_contributions(
            db_session,
            **kwargs,
            row_keys=["history", "history", "fallback", "hidden", "missing"],
        )
        assert bounded == full
        assert {key: value.id for key, value in bounded.items()} == (
            expected_branch if selected_branch else expected_main
        )
        assert lookup_existing_contributions(db_session, **kwargs, row_keys=[]) == {}

        for scope_field in ("project_id", "tenant_id", "datatable_id"):
            mismatched = {**kwargs, scope_field: uuid.uuid4()}
            assert lookup_existing_contributions(
                db_session, **mismatched, row_keys=["history", "fallback"]
            ) == {}
