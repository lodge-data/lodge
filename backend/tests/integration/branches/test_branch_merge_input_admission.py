"""Protected branch inputs follow the current authority of the signed-in operator."""

import uuid

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.api.auth.api_key_access import merge_requested_via
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.transforms import Transform
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.service import update_app_workspace
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    record_branch_change,
    set_change_staged,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.project_branches.foreign_target_triggers import install_foreign_target_triggers
from backend.modules.project_branches.merge import (
    BranchRunCancelled,
    claim_branch_run,
    execute_branch_run,
    fail_branch_run,
)
from backend.tests.integration.branches.branch_merge_helpers import commit_kinds, data_table, new_branch
from backend.tests.integration.access.test_access_rules_engine import _actor, _review_rule_inputs, _run
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.data_access import access_fixture as access_fixture


def _seed_branch(session, f):
    branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Protected merge")
    main = Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type="person",
        canonical_name="Existing person",
        properties={"team": "first"},
    )
    session.add_all([branch, main])
    session.commit()
    with selected_branch_scope(branch.id):
        draft = ensure_working_copy(
            session, main, resource_kind="entity", display_name=main.canonical_name
        )
        draft.properties = {"team": "second"}
        imported = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name="Imported record",
            properties={"team": "first"},
            source_locator={"row": 1},
        )
        session.add_all([draft, imported])
        session.flush()
        relation = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            project_branch_id=branch.id,
            from_entity_id=imported.id,
            to_entity_id=draft.id,
            relationship_type="refers_to_person",
            review_status="accepted",
            properties={"team": "first"},
            source_locator={"row": 1},
        )
        session.add(relation)
        session.flush()
        for kind, identifier in (("entity", imported.id), ("relationship", relation.id)):
            change = record_branch_change(
                session,
                project_id=f.project,
                tenant_id=f.tenant,
                resource_kind=kind,
                resource_id=identifier,
                display_name=kind,
            )
            assert change is not None
            set_change_staged(
                session, branch=branch, change_id=change.id, staged=True, actor_id=None
            )
        commit_staged_changes(session, branch=branch, message="Import one record", actor_id=None)
        session.commit()
    return branch, main.id, draft.id, relation.id


def _protect_records(session, f):
    for kind in ("entity", "relationship"):
        stored = create_rule(
            session,
            f.project,
            _actor(f),
            name=f"Protect {kind} by team",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": [kind]},
                    "scopes": [
                        {
                            "dimension_id": f.dimension,
                            "values": {"source": "field", "path": ["properties", "team"]},
                        }
                    ],
                }
            ),
        )
        _review_rule_inputs(session, f, stored.id)
    session.commit()


@pytest.mark.integration
@pytest.mark.parametrize("method", ["session", "api_key", "revoked", "interrupted"])
def test_merge_relocation_and_endpoint_remap_require_current_authority(
    owner_engine, access_fixture, method
):
    f = access_fixture
    with tenant_scope(f.tenant), Session(owner_engine, expire_on_commit=False) as session:
        install_foreign_target_triggers(session)
        install_adoption_triggers(session)
        session.commit()
        branch, main_id, draft_id, link_id = _seed_branch(session, f)
        _protect_records(session, f)
        _run(owner_engine)
        if method == "revoked":
            session.execute(
                text("DELETE FROM access_key_authorities WHERE project_id=:project"),
                {"project": f.project},
            )
            session.commit()
        with selected_branch_scope(branch.id):
            via = merge_requested_via(
                AuthUser(
                    user_id=f.principal.principal_id,
                    email="merge-operator@example.test",
                    display_name="Merge operator",
                    granted_scopes=["merge:branches"] if method == "api_key" else None,
                    api_key_id=uuid.uuid4() if method == "api_key" else None,
                )
            )
            run = enqueue_branch_run(
                session,
                branch=branch,
                action="merge",
                actor_id=uuid.UUID(f.principal.principal_id),
                requested_via=via,
                leave_uncommitted=1,
            )
            session.commit()
            claimed = claim_branch_run(session, run_id=run.id)
        assert claimed is not None
        if method in {"api_key", "revoked"}:
            with pytest.raises(DBAPIError, match="Changing protected access inputs"):
                with branch_worker_scope(session):
                    execute_branch_run(session, run=claimed)
            session.rollback()
            assert (
                session.scalar(
                    text("SELECT project_branch_id FROM entities WHERE id=:id"), {"id": draft_id}
                )
                == branch.id
            )
            return
        if method == "interrupted":

            def interrupt(stage, *_progress):
                if stage == "layered_evict_foreign_lineage":
                    raise BranchRunCancelled("interrupted before promotion")

            lease = claimed.lease_token
            with branch_worker_scope(session), selected_branch_scope(branch.id):
                with pytest.raises(BranchRunCancelled, match="interrupted before promotion"):
                    execute_branch_run(session, run=claimed, publish_progress=interrupt)
                session.rollback()
                fail_branch_run(session, run=claimed, lease_token=lease, message="interrupted")
            for table, ref in (("entities", "id"), ("project_branch_changes", "resource_id")):
                scope_column = "project_branch_id" if table == "entities" else "branch_id"
                assert (
                    session.scalar(
                        text(f"SELECT {scope_column} FROM {table} WHERE {ref} = :id"),
                        {"id": draft_id},
                    )
                    == branch.id
                )
            assert (
                session.scalar(
                    text("SELECT to_entity_id FROM entity_relationships WHERE id=:id"),
                    {"id": link_id},
                )
                == draft_id
            )
            return

        def access_lock_available():
            with Session(owner_engine) as competing_refresh:
                return competing_refresh.scalar(
                    text(
                        "SELECT pg_try_advisory_xact_lock("
                        "hashtextextended(CAST(:project AS text),1963))"
                    ),
                    {"project": f.project},
                )

        before_graph_writes = []
        before_ledger_locks = []

        def check_flip_lock(stage, *_progress):
            if stage == "layered_flip.absent_deletions":
                before_graph_writes.append(access_lock_available())

        def check_ledger_lock(execute_state):
            statement = str(execute_state.statement)
            if (
                "SELECT id, resource_kind, resource_id FROM project_branch_changes" in statement
                and "FOR UPDATE" in statement
            ):
                before_ledger_locks.append(access_lock_available())

        event.listen(session, "do_orm_execute", check_ledger_lock)
        try:
            with branch_worker_scope(session):
                report = execute_branch_run(session, run=claimed, publish_progress=check_flip_lock)
        finally:
            event.remove(session, "do_orm_execute", check_ledger_lock)
        assert before_graph_writes == [False]
        assert before_ledger_locks and not any(before_ledger_locks)
        assert report["left_out"]["changes"] == 1
        residual = uuid.UUID(report["membership"]["residual_branch_id"])
        assert (
            session.scalar(
                text("SELECT project_branch_id FROM entities WHERE id=:id"), {"id": draft_id}
            )
            == residual
        )
        assert (
            session.scalar(
                text("SELECT to_entity_id FROM entity_relationships WHERE id=:id"), {"id": link_id}
            )
            == main_id
        )


@pytest.mark.integration
@pytest.mark.parametrize("method", ["session", "api_key", "revoked"])
def test_committed_asset_promotion_requires_current_authority(owner_engine, access_fixture, method):
    f = access_fixture
    kind_tables = {
        "app_workspace": "app_workspaces",
        "datatable": "data_tables",
        "tabular_ontology_mapping": "tabular_ontology_mappings",
        "transform": "transforms",
    }
    with tenant_scope(f.tenant), Session(owner_engine, expire_on_commit=False) as session:
        install_foreign_target_triggers(session)
        install_adoption_triggers(session)
        project = session.get(Project, f.project)
        assert project is not None
        branch = new_branch(session, project)
        app = AppWorkspace(project_id=f.project, tenant_id=f.tenant, name="Staff app")
        session.add(app)
        session.commit()
        app_id = app.id

        with selected_branch_scope(branch.id):
            update_app_workspace(
                session, workspace=app, actor_id=None, expected_revision=1, name="Staff timeline"
            )
            table = data_table(project, "Touchpoint summary", project_branch_id=branch.id)
            transform = Transform(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch.id,
                display_name="Summarise activity",
                kind="sql",
            )
            session.add_all([table, transform])
            session.flush()
            mapping = TabularOntologyMapping(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch.id,
                datatable_id=table.id,
                name="Link summaries",
                schema_fingerprint="mapping-schema",
            )
            session.add(mapping)
            session.flush()
            assets = {
                "datatable": table.id,
                "transform": transform.id,
                "tabular_ontology_mapping": mapping.id,
            }
            for kind, identifier in assets.items():
                assert (
                    record_branch_change(
                        session,
                        project_id=f.project,
                        tenant_id=f.tenant,
                        resource_kind=kind,
                        resource_id=identifier,
                        display_name=kind,
                    )
                    is not None
                )
            session.commit()
        commit_kinds(session, branch, set(kind_tables))

        rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Protect sources and the staff app",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": list(kind_tables)},
                    "scopes": [
                        {
                            "dimension_id": f.dimension,
                            "values": {"source": "field", "path": ["id"]},
                        }
                    ],
                }
            ),
        )
        _review_rule_inputs(session, f, rule.id)
        session.commit()
        _run(owner_engine)
        if method == "revoked":
            session.execute(
                text("DELETE FROM access_key_authorities WHERE project_id=:project"),
                {"project": f.project},
            )
            session.commit()

        with selected_branch_scope(branch.id):
            requested_by = AuthUser(
                user_id=f.principal.principal_id,
                email="merge-operator@example.test",
                display_name="Merge operator",
                granted_scopes=["merge:branches"] if method == "api_key" else None,
                api_key_id=uuid.uuid4() if method == "api_key" else None,
            )
            run = enqueue_branch_run(
                session,
                branch=branch,
                action="merge",
                actor_id=uuid.UUID(f.principal.principal_id),
                requested_via=merge_requested_via(requested_by),
            )
            session.commit()
            claimed = claim_branch_run(session, run_id=run.id)
        assert claimed is not None
        with branch_worker_scope(session):
            if method == "session":
                execute_branch_run(session, run=claimed)
            else:
                with pytest.raises(DBAPIError, match="Changing protected access inputs"):
                    execute_branch_run(session, run=claimed)
                session.rollback()

        expected_owner = None if method == "session" else branch.id
        expected_app = "Staff timeline" if method == "session" else "Staff app"
        assert (
            session.scalar(text("SELECT name FROM app_workspaces WHERE id=:id"), {"id": app_id})
            == expected_app
        )
        for kind, identifier in assets.items():
            assert (
                session.scalar(
                    text(f"SELECT project_branch_id FROM {kind_tables[kind]} WHERE id=:id"),
                    {"id": identifier},
                )
                == expected_owner
            )
