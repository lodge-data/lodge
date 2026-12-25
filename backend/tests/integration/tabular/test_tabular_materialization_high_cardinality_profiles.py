"""High-cardinality tabular materialization profile-consolidation policy."""

import pytest
from sqlalchemy import event, func
from sqlmodel import Session, select

import backend.modules.ontology.tabular_mapping as service
import backend.modules.ontology.tabular_mapping.materialization.postprocessing as postprocessing
import backend.modules.ontology.tabular_mapping.materialization.scale_policy as scale_policy
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionContract,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _patch_rows,
    _seed_ontology,
)


def test_large_materialization_completes_profile_consolidation_by_default(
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
        name="Accounts",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="account_name",
    )
    monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 1)
    monkeypatch.setattr(postprocessing, "_FINALIZE_ENTITY_CHUNK", 1)
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"account_id": "acct-1", "account_name": "Acme"},
                {"account_id": "acct-2", "account_name": "Beta"},
            ]
        },
    )

    calls: list[int] = []
    original = service.materialize_entity_profiles_for_ids

    def track_profile_materialization(*args: object, **kwargs: object) -> object:
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(
        service,
        "materialize_entity_profiles_for_ids",
        track_profile_materialization,
    )
    profile_statements: list[str] = []

    def track_profile_sql(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        if "entity_profiles" in statement:
            profile_statements.append(statement)

    event.listen(db_session.get_bind(), "before_cursor_execute", track_profile_sql)

    try:
        run = materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
    finally:
        event.remove(db_session.get_bind(), "before_cursor_execute", track_profile_sql)
    db_session.commit()

    assert run.status == "completed"
    projection_run = _projection_run_for_materialization(db_session, run.id)
    assert projection_run.stage_statuses["profile_consolidation"]["status"] == "completed"
    assert len(calls) == 2
    assert (
        sum(
            "UPDATE entities" in statement or "INSERT INTO entity_profiles" in statement
            for statement in profile_statements
        )
        == 4
    )
    assert db_session.scalar(select(func.count()).select_from(EntityProfile)) == 2
    profiles = db_session.exec(select(EntityProfile).order_by(EntityProfile.display_name)).all()
    assert [(profile.display_name, profile.summary) for profile in profiles] == [
        ("Acme", "Materialized from DataTable Accounts"),
        ("Beta", "Materialized from DataTable Accounts"),
    ]
    assert all(profile.freshness_status == "fresh" for profile in profiles)
    assert all(profile.source_counts["tabular_contributions"] == 1 for profile in profiles)
    assert all(
        {group["property_name"] for group in profile.claim_groups}
        == {"_identity.account_id", "_tabular", "canonical_name", "context_summary"}
        for profile in profiles
    )
    native_snapshot = [
        (
            profile.summary,
            profile.profile_properties,
            profile.claim_groups,
            profile.conflicts,
            profile.provenance_summary,
            profile.source_counts,
            profile.generated_fields,
            profile.source_fingerprint,
            profile.last_source_at,
            profile.projection_run_id,
        )
        for profile in profiles
    ]
    service.materialize_entity_profiles_for_ids(
        db_session,
        [profile.entity_id for profile in profiles],
        actor_id=None,
        generate_llm_summaries=False,
    )
    reference_profiles = db_session.exec(
        select(EntityProfile).order_by(EntityProfile.display_name)
    ).all()
    reference_snapshot = [
        (
            profile.summary,
            profile.profile_properties,
            profile.claim_groups,
            profile.conflicts,
            profile.provenance_summary,
            profile.source_counts,
            profile.generated_fields,
            profile.source_fingerprint,
            profile.last_source_at,
            profile.projection_run_id,
        )
        for profile in reference_profiles
    ]
    assert native_snapshot == reference_snapshot


def test_explicit_inline_profile_mode_completes_at_large_scale(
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
        name="Accounts Inline",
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
        "profile_consolidation_mode": "inline",
    }
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 1)
    _patch_rows(
        monkeypatch,
        {table.id: [{"account_id": "acct-1", "account_name": "Acme"}]},
    )
    calls: list[int] = []
    original = service.materialize_entity_profiles_for_ids

    def track_profile_materialization(*args: object, **kwargs: object) -> object:
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(
        service, "materialize_entity_profiles_for_ids", track_profile_materialization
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
    assert projection_run.stage_statuses["profile_consolidation"]["status"] == "completed"
    assert calls
    assert db_session.scalar(select(func.count()).select_from(EntityProfile)) == 1
    assert (
        run.execution_options["large_run_policy"]["overrides"]["profile_consolidation_mode"]
        is False
    )


def test_large_inline_profiles_resume_after_committed_page(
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
        name="Accounts Resumable Inline",
        columns=_columns("account_id", "account_name"),
        pk_columns=["account_id"],
        row_count=2,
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
        "profile_consolidation_mode": "inline",
    }
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 1)
    monkeypatch.setattr(postprocessing, "_FINALIZE_ENTITY_CHUNK", 1)
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"account_id": "acct-1", "account_name": "Acme"},
                {"account_id": "acct-2", "account_name": "Beta"},
            ]
        },
    )

    class _KillAfterProfilePage:
        killed = False

        def __call__(self) -> None:
            current = db_session.scalars(
                select(TabularOntologyMaterializationRun).where(
                    TabularOntologyMaterializationRun.mapping_id == mapping.id
                )
            ).one()
            db_session.commit()
            if current.execution_options.get("profile_consolidation_cursor") and not self.killed:
                self.killed = True
                raise RuntimeError("interrupted after profile page")

    checkpoint = _KillAfterProfilePage()
    with pytest.raises(RuntimeError, match="interrupted after profile page"):
        materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            phase_checkpoint=checkpoint,
        )
    db_session.rollback()
    interrupted = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id
        )
    ).one()
    assert interrupted.execution_options.get("profile_consolidation_cursor")

    completed = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=interrupted,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()
    assert completed.status == "completed"
    assert db_session.scalar(select(func.count()).select_from(EntityProfile)) == 2


def test_disabled_resolution_contract_defers_profile_consolidation_by_default(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["evidence_record"],
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="evidence_record",
            version=1,
            enabled=True,
            strategy=RESOLUTION_STRATEGY_DISABLED,
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
        )
    )
    table = _datatable(
        db_session,
        project,
        name="Evidence Records",
        columns=_columns("record_id", "record_name"),
        pk_columns=["record_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="evidence_record",
        identity_columns=["record_id"],
        name_column="record_name",
    )
    db_session.commit()
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {"record_id": "rec-1", "record_name": "Evidence one"},
                {"record_id": "rec-2", "record_name": "Evidence two"},
            ]
        },
    )

    def fail_profile_materialization(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("disabled resolution contracts should defer profiles")

    monkeypatch.setattr(
        service,
        "materialize_entity_profiles_for_ids",
        fail_profile_materialization,
    )

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=mapping.mapping_config,
    )
    assert validation.profile_consolidation_mode == "deferred"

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


def test_large_inline_profile_mode_completes_when_contract_allows_inline(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["evidence_record"],
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="evidence_record",
            version=1,
            enabled=True,
            strategy=RESOLUTION_STRATEGY_DISABLED,
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
        )
    )
    table = _datatable(
        db_session,
        project,
        name="Evidence Records Inline",
        columns=_columns("record_id", "record_name"),
        pk_columns=["record_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="evidence_record",
        identity_columns=["record_id"],
        name_column="record_name",
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "profile_consolidation_mode": "inline",
    }
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 1)
    _patch_rows(
        monkeypatch,
        {table.id: [{"record_id": "rec-1", "record_name": "Evidence one"}]},
    )
    calls: list[int] = []
    original = service.materialize_entity_profiles_for_ids

    def track_profile_materialization(*args: object, **kwargs: object) -> object:
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(
        service, "materialize_entity_profiles_for_ids", track_profile_materialization
    )

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=mapping.mapping_config,
    )
    assert validation.profile_consolidation_mode == "inline"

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
    assert projection_run.stage_statuses["profile_consolidation"]["status"] == "completed"
    assert calls
    policy = run.execution_options["large_run_policy"]
    assert policy["admitted"] is True
    assert policy["overrides"]["profile_consolidation_mode"] is False
    assert policy["implementations"]["profile_consolidation"] == "paged_resumable"


def _projection_run_for_materialization(session: Session, run_id):
    metadata = {"tabular_materialization_run_id": str(run_id)}
    projection_run = session.scalar(
        select(OntologyProjectionRun).where(OntologyProjectionRun.metadata_json.contains(metadata))
    )
    assert projection_run is not None
    return projection_run
