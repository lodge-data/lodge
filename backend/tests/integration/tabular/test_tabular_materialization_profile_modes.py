"""Profile-consolidation mapping-mode validation and execution contracts."""

from __future__ import annotations

import pytest
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping as service
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)
from backend.tests.integration.tabular.test_tabular_materialization_high_cardinality_profiles import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _projection_run_for_materialization,
    _seed_ontology,
)


def test_profile_consolidation_mode_can_defer_profiles(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts Deferred",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "profile_consolidation_mode": "deferred",
    }
    db_session.add(mapping)
    db_session.commit()
    _patch_rows(
        monkeypatch,
        {table.id: [{"account_id": "acct-1", "account_name": "Acme"}]},
    )

    def fail_profile_materialization(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("profile consolidation should be deferred")

    monkeypatch.setattr(
        service,
        "materialize_entity_profiles_for_ids",
        fail_profile_materialization,
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed"
    projection_run = _projection_run_for_materialization(db_session, run.id)
    assert projection_run.stage_statuses["profile_consolidation"]["status"] == "skipped"


def test_validator_rejects_unknown_profile_consolidation_mode(
    db_session: Session,
    project: Project,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts Bad Mode",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    config = {
        **mapping.mapping_config,
        "profile_consolidation_mode": "inline-now",
    }

    with pytest.raises(MappingValidationError, match="profile_consolidation_mode"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=config,
        )
