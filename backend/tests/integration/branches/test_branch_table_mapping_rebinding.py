"""A branch table retains its approved mapping when it gets a working copy."""

import uuid

import pytest
from sqlmodel import Session, select

from backend.api.ontology.entity_profile_writes import (
    EntityProfileUpdate,
    apply_entity_profile_update,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.managed_pipelines.apply_mapping_runtime import apply_tables
from backend.modules.managed_pipelines.branch_table_mapping import mapping_for_application
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
    promote_pending_resolution_run,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.observations.positional import active_mapping
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.replacement import (
    replaced_chain,
    validate_mapping_replacement,
    visible_mapping,
)
from backend.modules.project_branches.branch_checks_global import open_branch_runs
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import (
    claim_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.merge_layered_plan import load_state
from backend.tests.integration.branches.branch_merge_helpers import commit_everything
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _mapping,
    _seed_ontology,
)
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.branches.test_table_branch_copy_certificates import _branch
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.integration.network.test_tabular_cross_table_mapping_replacement import (
    _declare_review_note,
)
from backend.tests.support.branch_worker import branch_worker_scope

pytestmark = pytest.mark.integration


def _materialize_reviewed_entity(session, project, table, world):
    result = apply_tables(session, project=project, tables=[table], actor_id=None,
                          require_resolved=True)
    assert result.totals()["rows_applied"] == 10
    reviewed = session.exec(select(Entity).where(
        Entity.project_id == project.id, Entity.entity_type == "basketball_team"
    )).first()
    assert reviewed is not None
    user = session.get(User, project.owner_id)
    actor = AuthUser(user_id=str(user.id), email=user.email, display_name=user.display_name,
                     tenant_id=project.tenant_id)
    reviewed_id = reviewed.id
    session.commit()
    with principal_scope(world.f.principal), Session(world.engine) as review_session:
        apply_entity_profile_update(
            reviewed_id, EntityProfileUpdate(properties={"review_note": "Verified on film"}),
            actor, with_hints=False, session=review_session, deferred_audits=[],
        )
        review_session.commit()
    session.expire_all()
    return reviewed_id


@pytest.mark.parametrize("inherited_mapping", [False, True])
def test_copied_table_applies_approved_mapping_without_changing_main(
    world, monkeypatch, inherited_mapping
):
    w = world
    w.grant(w.f.first, w.f.second, w.f.marking)
    branch = _branch(w)
    with system(monkeypatch), tenant_scope(w.f.tenant), Session(w.owner_engine) as session:
        _seed_ontology(session, tenant_id=w.f.tenant, project_id=w.f.project,
                       entity_types=["basketball_team"])
        _declare_review_note(session, session.get(Project, w.f.project), "basketball_team")
        connector = ConnectorConfig(
            project_id=w.f.project, tenant_id=w.f.tenant, connector_type="espn",
            display_name="Source", credentials_encrypted="",
        )
        session.add(connector)
        session.flush()
        table = session.get(DataTable, w.table_id)
        table.connector_config_id = connector.id
        table.source_path = "games"
        table.pk_columns = ["id"]
        session.commit()
        if inherited_mapping:
            mapping = _mapping(session, table, entity_type="basketball_team",
                               identity_columns=["id"], name_column="name")
            mapping.mapping_config = {**mapping.mapping_config, "allow_no_property_mappings": True}
            session.commit()
            original_mapping_id = mapping.id
            reviewed_id = _materialize_reviewed_entity(session, session.get(Project, w.f.project),
                                                       table, w)
        session.refresh(connector)
        session.expunge(connector)
    with system(monkeypatch), tenant_scope(w.f.tenant), selected_branch_scope(branch.id):
        if not inherited_mapping:
            with Session(w.owner_engine) as session:
                table = session.get(DataTable, w.table_id)
                mapping = _mapping(session, table, entity_type="basketball_team",
                                   identity_columns=["id"], name_column="name")
                mapping.mapping_config = {
                    **mapping.mapping_config, "allow_no_property_mappings": True
                }
                session.commit()
                original_mapping_id = mapping.id
                reviewed_id = _materialize_reviewed_entity(
                    session, session.get(Project, w.f.project), table, w
                )
        output = commit_tabular_table(
            session_factory=lambda: Session(w.owner_engine), connector=connector,
            display_name="games", source_path="games", key_columns=["id"],
            rows=[{"id": 10, "score": 100, "name": "new"}], write_mode="upsert",
            idempotency_scope="branch-mapping-rebind",
        )
        working_id = uuid.UUID(output["id"])
        assert working_id != w.table_id
        with Session(w.owner_engine) as session:
            table = session.get(DataTable, working_id)
            project = session.get(Project, w.f.project)
            original_columns = table.columns
            table.columns = [
                {**column, "type": "incompatible"} if column["name"] == "id" else column
                for column in original_columns
            ]
            with pytest.raises(ManagedPipelineValidationError, match="schema changed"):
                mapping_for_application(session, table, actor_id=None)
            with pytest.raises(MappingValidationError, match="Identity column"):
                validate_mapping_replacement(
                    session, datatable=table, tenant_id=w.f.tenant,
                    config={"entity_type": "basketball_team", "identity_columns": ["id"],
                            "replaces_mapping_id": str(original_mapping_id)},
                )
            assert not session.exec(select(TabularOntologyMapping).where(
                TabularOntologyMapping.datatable_id == working_id
            )).all()
            table.columns = original_columns
            result = apply_tables(session, project=project, tables=[table], actor_id=None,
                                  require_resolved=True)
            session.commit()
            assert not result.unmapped
            assert result.totals()["rows_applied"] == 11
            assert result.totals()["rows_failed"] == 0
            mappings = session.exec(select(TabularOntologyMapping).where(
                TabularOntologyMapping.datatable_id == working_id,
                TabularOntologyMapping.status == "active",
            )).all()
            assert len(mappings) == 1
            assert mappings[0].project_branch_id == branch.id
            assert mappings[0].id != original_mapping_id
            assert mappings[0].mapping_config["replaces_mapping_id"] == str(original_mapping_id)
            predecessor = visible_mapping(session, original_mapping_id, tenant_id=w.f.tenant)
            assert predecessor.status == "superseded"
            assert predecessor.datatable_id == w.table_id
            assert predecessor.id in replaced_chain(session, mappings[0]).mapping_ids
            first_mapping_id = mappings[0].id
            apply_tables(session, project=project, tables=[table], actor_id=None,
                         require_resolved=True)
            session.commit()
            assert [item.id for item in session.exec(select(TabularOntologyMapping).where(
                TabularOntologyMapping.datatable_id == working_id,
                TabularOntologyMapping.status == "active",
            )).all()] == [first_mapping_id]
            teams = session.exec(select(Entity).where(
                Entity.project_id == w.f.project, Entity.entity_type == "basketball_team"
            )).all()
            assert len(teams) == 11
            reviewed = visible_scoped_row_or_none(session, Entity, reviewed_id)
            assert reviewed.properties["review_note"] == "Verified on film"
    with system(monkeypatch), Session(w.owner_engine) as session:
        original = session.get(TabularOntologyMapping, original_mapping_id)
        if inherited_mapping:
            assert original.datatable_id == w.table_id
            assert original.status == "active"
            assert original.project_branch_id is None
        else:
            assert original is None
    with tenant_scope(w.f.tenant), Session(w.owner_engine) as session:
        branch = session.get(ProjectBranch, branch.id)
        with selected_branch_scope(branch.id):
            run_id = promote_pending_resolution_run(
                session, project_id=w.f.project, entity_type_name="basketball_team"
            )
            if run_id is not None:
                execute_queued_resolution_run(session, run_id=run_id)
            assert not open_branch_runs(session)
            commit_everything(session, branch)
        owner_id = session.get(Project, w.f.project).owner_id
        merge_run = enqueue_branch_run(session, branch=branch, action="merge", actor_id=owner_id)
        claimed = claim_branch_run(session, run_id=merge_run.id)
        assert claimed is not None
        with branch_worker_scope(session):
            with pytest.raises(ValueError, match="branch table copy"):
                execute_branch_run(session, run=claimed)
            assert load_state(claimed) is None
        session.rollback()
        main_table = session.get(DataTable, w.table_id)
        main_mapping = active_mapping(session, main_table)
        if inherited_mapping:
            assert main_mapping.id == original_mapping_id
            assert session.get(Entity, reviewed_id).properties["review_note"] == "Verified on film"
        else:
            assert main_mapping is None
            assert session.get(Entity, reviewed_id) is None
