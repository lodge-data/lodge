from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.api.asset_provenance_coverage import (
    coverage_for_asset,
    current_unit_origin_classes,
)
from backend.models.access.users import User
from backend.models.assets.edges import (
    EMITTER_KIND_AGENT,
    EMITTER_KIND_SYSTEM,
    EMITTER_KIND_USER_DIRECT,
    EmitterEnvelope,
)
from backend.models.assets.provenance_operations import (
    ORIGIN_AI_CREATED,
    ORIGIN_CONNECTOR_IMPORTED,
    ORIGIN_HUMAN_AUTHORED,
    ORIGIN_LEGACY_UNATTRIBUTED,
    AssetUnitProvenance,
    ProvenanceOperation,
)
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.assets import AssetKind
from backend.modules.provenance.mutation_gateway import (
    ProvenanceContractError,
    create_provenance_operation,
    document_text_units,
    install_protected_asset_provenance_guards,
    record_asset_state_write,
    replace_current_unit_provenance,
    resolve_origin_class,
)
from backend.tests.support.owner_privileges import schema_owner


def test_document_content_update_requires_provenance_operation(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Protected document",
        materialized_text="Original paragraph",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()
    with schema_owner(db_session):
        install_protected_asset_provenance_guards(db_session)
    db_session.commit()

    workspace.materialized_text = "Invisible edit"
    db_session.add(workspace)
    with pytest.raises(IntegrityError, match="missing provenance operation"):
        db_session.flush()
    db_session.rollback()

    workspace = db_session.get(DocumentWorkspace, workspace.id)
    assert workspace is not None
    new_text = "Human paragraph one.\n\nHuman paragraph two."
    operation = create_provenance_operation(
        db_session,
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        project_id=workspace.project_id,
        operation_type="user_edit",
        origin_class=ORIGIN_HUMAN_AUTHORED,
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_USER_DIRECT,
            user_id=admin_user.id,
            tool_name="pytest",
        ),
        tenant_id=workspace.tenant_id,
    )
    workspace.materialized_text = new_text
    db_session.add(workspace)
    replace_current_unit_provenance(
        db_session,
        operation=operation,
        units=document_text_units(new_text),
    )
    db_session.commit()

    stored_operation = db_session.get(ProvenanceOperation, operation.id)
    assert stored_operation is not None
    assert stored_operation.origin_class == ORIGIN_HUMAN_AUTHORED
    coverage_rows = db_session.exec(select(AssetUnitProvenance)).all()
    assert {row.unit_key for row in coverage_rows} == {
        "paragraph:0:0:20",
        "paragraph:1:22:42",
    }
    coverage = coverage_for_asset(db_session, workspace)
    assert current_unit_origin_classes(db_session, workspace, coverage) == {
        "paragraph:0:0:20": ORIGIN_HUMAN_AUTHORED,
        "paragraph:1:22:42": ORIGIN_HUMAN_AUTHORED,
    }


def test_guard_installs_full_mutable_asset_contract(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    spreadsheet = SpreadsheetWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Protected workbook",
        state_json={},
    )
    operations = OntologyWorkspace(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Protected operations",
        settings_json={},
    )
    db_session.add(spreadsheet)
    db_session.add(operations)
    db_session.commit()
    with schema_owner(db_session):
        install_protected_asset_provenance_guards(db_session)
    db_session.commit()

    trigger_names = {
        name
        for (name,) in db_session.execute(
            text(
                """
                SELECT tgname
                FROM pg_trigger
                WHERE NOT tgisinternal
                AND tgname LIKE 'trg_%_provenance_guard'
                """
            )
        ).all()
    }
    assert trigger_names == {
        "trg_analysis_workspaces_provenance_guard",
        "trg_app_workspaces_provenance_guard",
        "trg_document_workspaces_provenance_guard",
        "trg_geographic_workspaces_provenance_guard",
        "trg_network_workspaces_provenance_guard",
        "trg_ontology_workspaces_provenance_guard",
        "trg_qualitative_workspaces_provenance_guard",
        "trg_spreadsheet_workspaces_provenance_guard",
        "trg_superset_dashboard_workspaces_provenance_guard",
        "trg_transforms_provenance_guard",
        "trg_video_workspaces_provenance_guard",
        "trg_videos_provenance_guard",
    }

    spreadsheet.state_json = {"sheets": {}}
    db_session.add(spreadsheet)
    with pytest.raises(IntegrityError, match="missing provenance operation"):
        db_session.flush()
    db_session.rollback()

    operations = db_session.get(OntologyWorkspace, operations.id)
    assert operations is not None
    operations.settings_json = {"layout": "mutated"}
    db_session.add(operations)
    with pytest.raises(IntegrityError, match="missing provenance operation"):
        db_session.flush()
    db_session.rollback()

    spreadsheet = db_session.get(SpreadsheetWorkspace, spreadsheet.id)
    assert spreadsheet is not None
    record_asset_state_write(
        db_session,
        target_kind=AssetKind.SPREADSHEET_WORKSPACE,
        target_id=spreadsheet.id,
        project_id=spreadsheet.project_id,
        tenant_id=spreadsheet.tenant_id,
        actor_id=admin_user.id,
        operation_type="user_edit",
        tool_name="pytest",
        unit_key="asset:whole",
        locator={},
        origin_class=ORIGIN_HUMAN_AUTHORED,
    )
    spreadsheet.state_json = {"sheets": {"sheet1": {"cellData": {}}}}
    db_session.add(spreadsheet)
    db_session.commit()

    operations = db_session.get(OntologyWorkspace, operations.id)
    assert operations is not None
    record_asset_state_write(
        db_session,
        target_kind=AssetKind.ONTOLOGY_WORKSPACE,
        target_id=operations.id,
        project_id=operations.project_id,
        tenant_id=operations.tenant_id,
        actor_id=admin_user.id,
        operation_type="user_edit",
        tool_name="pytest",
        unit_key="asset:settings",
        locator={},
        origin_class=ORIGIN_HUMAN_AUTHORED,
    )
    operations.settings_json = {"layout": "updated"}
    db_session.add(operations)
    db_session.commit()


def _agent_emitter(**overrides: object) -> EmitterEnvelope:
    fields: dict = {
        "emitter_kind": EMITTER_KIND_AGENT,
        "user_id": uuid.uuid4(),
        "model_id": "claude-opus-4-8",
        "conversation_id": uuid.uuid4(),
    }
    fields.update(overrides)
    return EmitterEnvelope(**fields)


def _user_emitter() -> EmitterEnvelope:
    return EmitterEnvelope(emitter_kind=EMITTER_KIND_USER_DIRECT, user_id=uuid.uuid4())


def _system_emitter() -> EmitterEnvelope:
    return EmitterEnvelope(emitter_kind=EMITTER_KIND_SYSTEM)


def test_resolve_origin_class_derives_from_emitter_kind() -> None:
    assert resolve_origin_class(_agent_emitter(), None) == ORIGIN_AI_CREATED
    assert (
        resolve_origin_class(
            _user_emitter(),
            None,
        )
        == ORIGIN_HUMAN_AUTHORED
    )


def test_resolve_origin_class_requires_explicit_class_for_system() -> None:
    with pytest.raises(ProvenanceContractError, match="must declare an origin class"):
        resolve_origin_class(_system_emitter(), None)


def test_resolve_origin_class_accepts_valid_declared_pairs() -> None:
    assert resolve_origin_class(_agent_emitter(), ORIGIN_AI_CREATED) == ORIGIN_AI_CREATED
    system = _system_emitter()
    assert resolve_origin_class(system, ORIGIN_HUMAN_AUTHORED) == ORIGIN_HUMAN_AUTHORED
    assert resolve_origin_class(system, ORIGIN_CONNECTOR_IMPORTED) == ORIGIN_CONNECTOR_IMPORTED
    user = _user_emitter()
    assert resolve_origin_class(user, ORIGIN_LEGACY_UNATTRIBUTED) == ORIGIN_LEGACY_UNATTRIBUTED


def test_resolve_origin_class_rejects_contradictions() -> None:
    with pytest.raises(ProvenanceContractError, match="not valid for emitter kind"):
        resolve_origin_class(_agent_emitter(), ORIGIN_HUMAN_AUTHORED)
    with pytest.raises(ProvenanceContractError, match="not valid for emitter kind"):
        resolve_origin_class(_user_emitter(), ORIGIN_AI_CREATED)
    with pytest.raises(ProvenanceContractError, match="not valid for emitter kind"):
        resolve_origin_class(_system_emitter(), ORIGIN_AI_CREATED)


def test_resolve_origin_class_rejects_unknown_emitter_kind() -> None:
    with pytest.raises(ProvenanceContractError, match="unknown emitter kind"):
        resolve_origin_class(
            EmitterEnvelope(emitter_kind="user", user_id=uuid.uuid4()),
            ORIGIN_HUMAN_AUTHORED,
        )


def test_resolve_origin_class_rejects_ai_context_on_non_agent_emitters() -> None:
    with pytest.raises(ProvenanceContractError, match="model/conversation context"):
        resolve_origin_class(
            EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=uuid.uuid4(),
                model_id="claude-opus-4-8",
            ),
            ORIGIN_HUMAN_AUTHORED,
        )
