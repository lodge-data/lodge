"""The concrete-table scope probe must answer exactly like the evidence view."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.relationship_contributions.scope_exists import (
    relationship_contribution_scope_exists,
)
from backend.modules.ontology.tabular_mapping import (
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization import relationship_inputs
from backend.tests.integration.tabular.test_tabular_materialization_provenance_modes import (
    _columns,
    _datatable,
    _patch_rows,
    _seed_entity_type,
)
from backend.tests.integration.tabular.test_tabular_materialization_relationship_row_mode import (
    _custom_mapping,
    _seed_relationship_type,
)
from backend.tests.support.main_membership import join_main

pytestmark = pytest.mark.usefixtures("acting_admin")

_VIEW_PROBE = text(
    """
    SELECT 1
    FROM ontology_relationship_evidence
    WHERE project_id = :project_id
      AND tenant_id IS NOT DISTINCT FROM :tenant_id
      AND project_branch_id IS NOT DISTINCT FROM :project_branch_id
      AND source_asset_kind = :source_asset_kind
      AND source_asset_id = :source_asset_id
      AND write_scope = :write_scope
    LIMIT 1
    """
)


# (physical contributions, compact assertions, bundles) each mode must write,
# so a probe passing here is proven against the evidence kind it names.
_EXPECTED_EVIDENCE_COUNTS = {
    "legacy": (1, 0, 0),
    "dual": (1, 1, 0),
    "compact": (0, 1, 0),
    "bundled": (0, 0, 1),
}


def _evidence_counts(session: Session) -> tuple[int, int, int]:
    return tuple(
        session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        for table in (
            "ontology_relationship_contributions",
            "tabular_relationship_assertions",
            "tabular_relationship_bundles",
        )
    )


def _relationship_envelope(
    project: Project,
    datatable: DataTable,
    mapping_id: uuid.UUID,
    *,
    project_branch_id: uuid.UUID | None = None,
) -> ProjectionEnvelope:
    return ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=project_branch_id,
        source=AssetSelection(asset_kind=AssetKind.DATATABLE, asset_id=datatable.id),
        projector_id=tabular_relationship_projector_id(mapping_id),
        write_scope=tabular_relationship_write_scope(mapping_id),
    )


def _scope_exists_matches_view(
    session: Session, project: Project, envelope: ProjectionEnvelope
) -> bool:
    concrete = relationship_contribution_scope_exists(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        projection_envelope=envelope,
    )
    view = (
        session.execute(
            _VIEW_PROBE,
            {
                "project_id": project.id,
                "tenant_id": project.tenant_id,
                "project_branch_id": envelope.project_branch_id,
                "source_asset_kind": envelope.source.asset_kind.value,
                "source_asset_id": envelope.source.asset_id,
                "write_scope": envelope.write_scope,
            },
        ).first()
        is not None
    )
    assert concrete is view
    return concrete


def _seed_contact_graph(
    session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> tuple[DataTable, TabularOntologyMapping, DataTable, TabularOntologyMapping]:
    _seed_entity_type(session, project, "account")
    _seed_entity_type(session, project, "contact")
    _seed_relationship_type(
        session,
        project,
        name="contact_at_account",
        from_entity_type="contact",
        to_entity_type="account",
    )
    account_table = _datatable(
        session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    contact_table = _datatable(
        session,
        project,
        name="Contacts",
        columns=_columns("contact_id", "account_id", "full_name"),
        pk_columns=["contact_id"],
        row_count=1,
    )
    account_mapping = _custom_mapping(
        session,
        account_table,
        {
            "entity_type": "account",
            "display_name": "Account",
            "identity_columns": ["account_id"],
            "name_column": "account_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(account_table),
            "property_provenance_mode": "row",
        },
    )
    contact_mapping = _custom_mapping(
        session,
        contact_table,
        {
            "entity_type": "contact",
            "display_name": "Contact",
            "identity_columns": ["contact_id"],
            "name_column": "full_name",
            "property_mappings": [],
            "relationship_mappings": [
                {
                    "relationship_type": "contact_at_account",
                    "source_columns": ["account_id"],
                    "target_mapping_id": str(account_mapping.id),
                    "target_identity_columns": ["account_id"],
                    "target_entity_type": "account",
                }
            ],
            "schema_fingerprint": schema_fingerprint(contact_table),
            "property_provenance_mode": "row",
        },
    )
    _patch_rows(
        monkeypatch,
        {
            account_table.id: [{"account_id": "acct-1", "account_name": "Acme"}],
            contact_table.id: [
                {"contact_id": "contact-1", "account_id": "acct-1", "full_name": "Ada"}
            ],
        },
    )
    return account_table, account_mapping, contact_table, contact_mapping


@pytest.mark.parametrize("ledger_mode", ["legacy", "dual", "compact", "bundled"])
def test_scope_exists_sees_every_evidence_kind_and_not_a_fresh_mapping(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ledger_mode: str,
) -> None:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    account_table, account_mapping, contact_table, contact_mapping = _seed_contact_graph(
        db_session, project, monkeypatch
    )
    progress = []
    original_probe = relationship_inputs.relationship_contribution_scope_exists

    def checked_probe(*args, **kwargs):
        assert progress[-1] == ("checking_relationship_evidence", 0, None)
        return original_probe(*args, **kwargs)

    monkeypatch.setattr(
        relationship_inputs, "relationship_contribution_scope_exists", checked_probe
    )
    fresh_envelope = _relationship_envelope(project, contact_table, contact_mapping.id)
    assert _scope_exists_matches_view(db_session, project, fresh_envelope) is False

    for mapping, datatable in ((account_mapping, account_table), (contact_mapping, contact_table)):
        run = materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            progress_callback=lambda *values: progress.append(values),
        )
        assert run.status == "completed", run.failures
    db_session.commit()

    assert _evidence_counts(db_session) == _EXPECTED_EVIDENCE_COUNTS[ledger_mode]
    assert _scope_exists_matches_view(db_session, project, fresh_envelope) is True
    if ledger_mode == "bundled":
        # Unequal arrays cannot be persisted; out-of-range ordinals can.
        with pytest.raises(IntegrityError, match="parallel_arrays"):
            with db_session.begin_nested():
                db_session.execute(
                    text("UPDATE tabular_relationship_bundles SET mapping_ordinals = '{}'")
                )
        # Evidence identity outlives the source projection run after reuse.
        db_session.execute(text("UPDATE tabular_relationship_bundles SET projection_run_id = NULL"))
        assert _scope_exists_matches_view(db_session, project, fresh_envelope) is True
        db_session.execute(
            text(
                "UPDATE tabular_relationship_bundles "
                "SET target_entity_ids = ARRAY[gen_random_uuid()], mapping_ordinals = ARRAY[999]"
            )
        )
        assert _scope_exists_matches_view(db_session, project, fresh_envelope) is True
        db_session.execute(
            text(
                "UPDATE tabular_relationship_bundles SET relationship_ids = '{}', "
                "target_entity_ids = '{}', evidence_ids = '{}', mapping_ordinals = '{}', "
                "valid_from_values = '{}', valid_to_values = '{}'"
            )
        )
        assert _scope_exists_matches_view(db_session, project, fresh_envelope) is False

    # An entity-only mapping has source rows but no relationship evidence.
    assert (
        _scope_exists_matches_view(
            db_session,
            project,
            _relationship_envelope(project, account_table, account_mapping.id),
        )
        is False
    )
    # A new mapping version over the same table owns a fresh scope.
    assert (
        _scope_exists_matches_view(
            db_session,
            project,
            _relationship_envelope(project, contact_table, uuid.uuid4()),
        )
        is False
    )
    # A branch scope does not see Main evidence.
    other_branch_id = uuid.uuid4()
    with project_branch_scope(other_branch_id):
        assert (
            _scope_exists_matches_view(
                db_session,
                project,
                _relationship_envelope(
                    project, contact_table, contact_mapping.id, project_branch_id=other_branch_id
                ),
            )
            is False
        )


@pytest.mark.parametrize("ledger_mode", ["legacy", "compact", "bundled"])
def test_scope_exists_on_a_branch(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ledger_mode: str,
) -> None:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    account_table, account_mapping, contact_table, contact_mapping = _seed_contact_graph(
        db_session, project, monkeypatch
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Scope probe",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        branch_account_mapping = _custom_mapping(
            db_session, account_table, account_mapping.mapping_config
        )
        branch_contact_config = {
            **contact_mapping.mapping_config,
            "relationship_mappings": [
                {**rule, "target_mapping_id": str(branch_account_mapping.id)}
                for rule in contact_mapping.mapping_config["relationship_mappings"]
            ],
        }
        branch_contact_mapping = _custom_mapping(db_session, contact_table, branch_contact_config)
        for mapping, datatable in (
            (branch_account_mapping, account_table),
            (branch_contact_mapping, contact_table),
        ):
            run = materialize_tabular_ontology_mapping(
                db_session,
                mapping=mapping,
                datatable=datatable,
                tenant_id=project.tenant_id,
                actor_id=project.owner_id,
            )
            assert run.status == "completed", run.failures
        db_session.commit()

        assert _evidence_counts(db_session) == _EXPECTED_EVIDENCE_COUNTS[ledger_mode]
        if ledger_mode == "bundled":
            db_session.execute(
                text("UPDATE tabular_relationship_bundles SET projection_run_id = NULL")
            )

        assert (
            _scope_exists_matches_view(
                db_session,
                project,
                _relationship_envelope(
                    project, contact_table, branch_contact_mapping.id, project_branch_id=branch.id
                ),
            )
            is True
        )
        # The branch does not see a fresh mapping.
        assert (
            _scope_exists_matches_view(
                db_session,
                project,
                _relationship_envelope(
                    project, contact_table, uuid.uuid4(), project_branch_id=branch.id
                ),
            )
            is False
        )
    # Main does not see branch evidence.
    assert (
        _scope_exists_matches_view(
            db_session,
            project,
            _relationship_envelope(project, contact_table, branch_contact_mapping.id),
        )
        is False
    )
    # Once the branch joins Main by layered merge, its evidence is Main's.
    join_main(db_session, project, branch)
    assert (
        relationship_contribution_scope_exists(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            projection_envelope=_relationship_envelope(
                project, contact_table, branch_contact_mapping.id
            ),
        )
        is True
    )
