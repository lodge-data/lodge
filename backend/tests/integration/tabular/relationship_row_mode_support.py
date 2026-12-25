"""Branch replacement assertions for the relationship ledger integration scenario."""

from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping import (
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import _patch_rows


def _custom_mapping(
    session: Session, table: DataTable, config: dict[str, Any], *, version: int = 1
) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=version,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def verify_branch_ledger_replacement(
    db_session, project, monkeypatch, account_table, contact_table, contact_mapping, ledger_mode
):
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Relationship ledger compatibility",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        branch_mapping = _custom_mapping(
            db_session,
            contact_table,
            contact_mapping.mapping_config,
        )
        branch_mapping_id = branch_mapping.id
        branch_run = materialize_tabular_ontology_mapping(
            db_session,
            mapping=branch_mapping,
            datatable=contact_table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        branch_run_status = branch_run.status
        branch_run_failures = branch_run.failures
        db_session.commit()
    assert branch_run_status == "completed", branch_run_failures
    branch_relationship_rows = list(
        db_session.scalars(
            select(EntityTabularContribution)
            .where(
                col(EntityTabularContribution.mapping_id) == branch_mapping_id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
            .execution_options(include_all_project_branches=True)
        )
    )
    assert len(branch_relationship_rows) == 2
    assert {row.project_branch_id for row in branch_relationship_rows} == {branch.id}

    new_contact_rows = [
        {"contact_id": "contact-3", "account_id": "acct-1", "full_name": "Lin"},
        {"contact_id": "contact-4", "account_id": "acct-2", "full_name": "Edsger"},
    ]
    _patch_rows(
        monkeypatch,
        {
            account_table.id: [
                {"account_id": "acct-1", "account_name": "Acme"},
                {"account_id": "acct-2", "account_name": "Beta"},
            ],
            contact_table.id: new_contact_rows,
        },
    )
    with project_branch_scope(branch.id):
        # Approval supersedes the prior version before replacement cleanup.
        branch_mapping.status = "superseded"
        db_session.add(branch_mapping)
        db_session.commit()
        pending_mapping = _custom_mapping(
            db_session,
            contact_table,
            contact_mapping.mapping_config,
            version=2,
        )
        pending_mapping_id = pending_mapping.id
        pending_run = materialize_tabular_ontology_mapping(
            db_session,
            mapping=pending_mapping,
            datatable=contact_table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        pending_run_status = pending_run.status
        pending_run_failures = pending_run.failures
        db_session.commit()
    assert pending_run_status == "completed", pending_run_failures
    pending_relationship_rows = list(
        db_session.scalars(
            select(EntityTabularContribution)
            .where(
                col(EntityTabularContribution.mapping_id) == pending_mapping_id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
            .execution_options(include_all_project_branches=True)
        )
    )
    # Generic ledgers retain branch relationship source products. Bundled
    # mode carries that evidence in the bundle joined to the stable entity
    # source contribution, so no relationship-scoped source row is emitted.
    assert len(pending_relationship_rows) == (0 if ledger_mode == "bundled" else 2)
    logical_counts = {
        project_branch_id: int(count)
        for project_branch_id, count in db_session.execute(
            text(
                """
                SELECT project_branch_id, count(*)::bigint
                FROM ontology_relationship_evidence
                WHERE project_id = :project_id
                  AND tenant_id IS NOT DISTINCT FROM :tenant_id
                GROUP BY project_branch_id
                """
            ),
            {"project_id": project.id, "tenant_id": project.tenant_id},
        )
    }
    assert logical_counts == {None: 2, branch.id: 2}, logical_counts
    assert (
        db_session.scalar(
            text(
                """
                SELECT count(*)::bigint
                FROM ontology_relationship_evidence evidence
                JOIN entity_relationships relationship
                  ON relationship.id = evidence.relationship_id
                WHERE evidence.project_id = :project_id
                  AND evidence.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND (
                    relationship.project_id IS DISTINCT FROM evidence.project_id
                    OR relationship.tenant_id IS DISTINCT FROM evidence.tenant_id
                    OR relationship.project_branch_id
                        IS DISTINCT FROM evidence.project_branch_id
                  )
                """
            ),
            {"project_id": project.id, "tenant_id": project.tenant_id},
        )
        == 0
    )
