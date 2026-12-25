"""Branch write cases for the public delete, archive and retire operations.

Each case removes a Main record from a fresh branch twice. The first removal is
recorded on the branch (a fork carrying the archive, or a tombstone); the second
either finds the record already removed (idempotent 204/200) or gone (404). Main
keeps the record in every case, and the branch ledger proves the removal is a
branch fact that merge can carry.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.project_branches import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.workspaces.app import AppWorkspace
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
)
from backend.tests.support.branch_main_writes import BranchWriteCase, main_entity, main_row
from backend.tests.support.branch_main_writes_ontology import _seed_edge
from backend.tests.support.branch_main_writes_operations import _seed_operations
from backend.tests.support.branch_main_writes_schema import _seed_types
from backend.tests.support.branch_main_writes_tabular import _native_tables, _seed_tabular

_GONE = (204, 404)


def _branch_change(session: Session, context: dict[str, Any], kind: str, logical_id: Any):
    session.expire_all()
    return session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == context["branch_id"])
        .where(ProjectBranchChange.resource_kind == kind)
        .where(ProjectBranchChange.logical_resource_id == logical_id)
        .execution_options(include_all_project_branches=True)
    ).first()


def _working_copy(session: Session, model: type, context: dict[str, Any], kind: str, logical_id):
    change = _branch_change(session, context, kind, logical_id)
    assert change is not None, f"no branch change recorded for {kind} {logical_id}"
    return session.exec(
        select(model)
        .where(col(model.id) == change.resource_id)
        .where(col(model.project_branch_id) == context["branch_id"])
        .execution_options(include_all_project_branches=True)
    ).first()


def _project(context: dict[str, Any]) -> str:
    return str(context["project"].id)


# Entities -------------------------------------------------------------------


def _seed_person(session: Session, project: Project, _user: User) -> dict[str, Any]:
    return {"project": project, "entity": main_entity(session, project, name="Ada Wrong")}


def _seed_archived_person(session: Session, project: Project, user: User) -> dict[str, Any]:
    context = _seed_person(session, project, user)
    context["entity"].archived_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    session.add(context["entity"])
    session.commit()
    return context


def _entity_delete_request(context: dict[str, Any], _attempt: int):
    return (
        "DELETE",
        f"/api/ontology/entities/{context['entity'].id}?project_id={_project(context)}",
        None,
    )


def _entity_restore_request(context: dict[str, Any], _attempt: int):
    return (
        "POST",
        f"/api/ontology/entities/{context['entity'].id}/restore?project_id={_project(context)}",
        None,
    )


def _entity_archived_only_on_branch(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, Entity, context["entity"].id).archived_at is None
    copy = _working_copy(session, Entity, context, "entity", context["entity"].id)
    assert copy is not None and copy.archived_at is not None


def _entity_restored_only_on_branch(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, Entity, context["entity"].id).archived_at is not None
    assert _branch_change(session, context, "entity", context["entity"].id) is None


# Relationships ----------------------------------------------------------------


def _relationship_delete_request(context: dict[str, Any], _attempt: int):
    return (
        "DELETE",
        f"/api/ontology/relationships/{context['edge'].id}?project_id={_project(context)}",
        None,
    )


def _edge_tombstoned_only_on_branch(session: Session, context: dict[str, Any]) -> None:
    edge = main_row(session, EntityRelationship, context["edge"].id)
    assert edge.relationship_type == "knows"
    change = _branch_change(session, context, "relationship", edge.id)
    assert change is not None and change.change_type == "deleted"


# Observations -----------------------------------------------------------------


def _seed_observation(session: Session, project: Project, user: User) -> dict[str, Any]:
    entity = main_entity(session, project, name="Ada Located")
    observation, _ = insert_entity_timeseries_observation(
        session,
        entity=entity,
        property_name="location",
        observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        valid_from=datetime(2022, 8, 1, tzinfo=timezone.utc),
        valid_to=None,
        value="Austin",
        value_type="string",
        evidence="Seeded on Main.",
        source_locator=None,
        idempotency_key=None,
        actor_id=user.id,
    )
    session.commit()
    return {"project": project, "entity": entity, "observation_id": observation.id}


def _observation_delete_request(context: dict[str, Any], _attempt: int):
    return (
        "DELETE",
        f"/api/ontology/entities/{context['entity'].id}/timeseries/location/observations/"
        f"{context['observation_id']}?project_id={_project(context)}",
        None,
    )


def _observation_kept(session: Session, context: dict[str, Any]) -> None:
    session.expire_all()
    row = session.get(EntityTimeSeriesObservation, context["observation_id"])
    assert row is not None and row.project_branch_id is None and row.value == "Austin"


# Rules and operation types ----------------------------------------------------


def _rule_delete_request(context: dict[str, Any], _attempt: int):
    return ("DELETE", f"/api/ontology/operational-rules/{context['rule'].id}", None)


def _rule_archived_only_on_branch(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, OperationalRule, context["rule"].id).archived_at is None
    copy = _working_copy(session, OperationalRule, context, "operational_rule", context["rule"].id)
    assert copy is not None and copy.archived_at is not None and copy.enabled is False


def _seed_operation_type_without_rule(
    session: Session, project: Project, user: User
) -> dict[str, Any]:
    context = _seed_operations(session, project, user)
    context["rule"].archived_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    session.add(context["rule"])
    session.commit()
    return context


def _operation_type_delete_request(context: dict[str, Any], _attempt: int):
    return ("DELETE", f"/api/ontology/operation-types/{context['operation_type'].id}", None)


def _operation_type_archived_only_on_branch(session: Session, context: dict[str, Any]) -> None:
    type_id = context["operation_type"].id
    assert main_row(session, OntologyOperationTypeDefinition, type_id).status == "active"
    copy = _working_copy(
        session, OntologyOperationTypeDefinition, context, "ontology_operation", type_id
    )
    assert copy is not None and copy.status == "archived"


# Types ------------------------------------------------------------------------


def _type_url(context: dict[str, Any], family: str, suffix: str = "") -> str:
    key = "entity_type" if family == "entity-types" else "relationship_type"
    return f"/api/admin/{family}/{context[key].id}{suffix}?project_id={_project(context)}"


def _types_kept(session: Session, context: dict[str, Any]) -> None:
    entity_type = main_row(session, EntityTypeDefinition, context["entity_type"].id)
    relationship_type = main_row(
        session, RelationshipTypeDefinition, context["relationship_type"].id
    )
    assert entity_type.deprecated_at is None and relationship_type.deprecated_at is None


# Documents, workspaces, connectors, mappings ----------------------------------


def _seed_document(session: Session, project: Project, _user: User) -> dict[str, Any]:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Wrong upload",
        source_path=f"uploads/{uuid.uuid4().hex}.txt",
        processing_status="completed",
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    return {"project": project, "document": document}


def _document_kept(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, Document, context["document"].id).deleted_at is None


def _seed_connector(session: Session, project: Project, _user: User) -> dict[str, Any]:
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        display_name="Prices",
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json={"coin_ids": ["bitcoin"]},
    )
    session.add(connector)
    session.commit()
    session.refresh(connector)
    return {"project": project, "connector": connector}


def _connector_kept(session: Session, context: dict[str, Any]) -> None:
    main_row(session, ConnectorConfig, context["connector"].id)
    change = _branch_change(session, context, "connector", context["connector"].id)
    assert change is not None and change.change_type == "deleted"


def _sheet_kept(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, SpreadsheetWorkspace, context["sheet"].id).name == "Budget"


def _app_kept(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, AppWorkspace, context["app"].id).archived_at is None


def _mapping_kept(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, TabularOntologyMapping, context["mapping"].id).status == "active"
    copy = _working_copy(
        session, TabularOntologyMapping, context, "tabular_ontology_mapping", context["mapping"].id
    )
    assert copy is not None and copy.status == "retired"


def _mapping_paused_in_branch(session: Session, context: dict[str, Any]) -> None:
    main = main_row(session, TabularOntologyMapping, context["mapping"].id)
    assert main.status == "active" and main.automatic_refresh_paused_at is None
    copy = _working_copy(
        session, TabularOntologyMapping, context, "tabular_ontology_mapping", context["mapping"].id
    )
    assert copy is not None and copy.automatic_refresh_paused_at is not None


def _fixed(method: str, url, body=None):
    def request(context: dict[str, Any], _attempt: int):
        return (method, url(context) if callable(url) else url, body)

    return request


DELETE_CASES: list[BranchWriteCase] = [
    BranchWriteCase(
        route="DELETE /api/ontology/entities/{entity_id}",
        seed=_seed_person,
        request=_entity_delete_request,
        verify_main=_entity_archived_only_on_branch,
        ok_statuses=(204,),
    ),
    BranchWriteCase(
        route="POST /api/ontology/entities/{entity_id}/restore",
        seed=_seed_archived_person,
        request=_entity_restore_request,
        verify_main=_entity_restored_only_on_branch,
        main_only_status=409,
    ),
    BranchWriteCase(
        route="DELETE /api/ontology/relationships/{relationship_id}",
        seed=_seed_edge,
        request=_relationship_delete_request,
        verify_main=_edge_tombstoned_only_on_branch,
        ok_statuses=(204,),
        repeat_statuses=(404,),
    ),
    BranchWriteCase(
        route=(
            "DELETE /api/ontology/entities/{entity_id}/timeseries/{property_name}"
            "/observations/{observation_id}"
        ),
        seed=_seed_observation,
        request=_observation_delete_request,
        verify_main=_observation_kept,
        main_only_status=409,
    ),
    BranchWriteCase(
        route="DELETE /api/ontology/operational-rules/{rule_id}",
        seed=_seed_operations,
        request=_rule_delete_request,
        verify_main=_rule_archived_only_on_branch,
        ok_statuses=(204,),
    ),
    BranchWriteCase(
        route="DELETE /api/ontology/operation-types/{operation_type_id}",
        seed=_seed_operation_type_without_rule,
        request=_operation_type_delete_request,
        verify_main=_operation_type_archived_only_on_branch,
        ok_statuses=(204,),
    ),
    BranchWriteCase(
        route="DELETE /api/admin/entity-types/{type_id}",
        seed=_seed_types,
        request=_fixed("DELETE", lambda c: _type_url(c, "entity-types")),
        verify_main=_types_kept,
        ok_statuses=(204,),
        repeat_statuses=(404,),
    ),
    BranchWriteCase(
        route="POST /api/admin/entity-types/{type_id}/deprecate",
        seed=_seed_types,
        request=_fixed("POST", lambda c: _type_url(c, "entity-types", "/deprecate")),
        verify_main=_types_kept,
    ),
    BranchWriteCase(
        route="DELETE /api/admin/relationship-types/{type_id}",
        seed=_seed_types,
        request=_fixed("DELETE", lambda c: _type_url(c, "relationship-types")),
        verify_main=_types_kept,
        ok_statuses=(204,),
        repeat_statuses=(404,),
    ),
    BranchWriteCase(
        route="POST /api/admin/relationship-types/{type_id}/deprecate",
        seed=_seed_types,
        request=_fixed("POST", lambda c: _type_url(c, "relationship-types", "/deprecate")),
        verify_main=_types_kept,
    ),
    BranchWriteCase(
        route="DELETE /api/documents/{document_id}",
        seed=_seed_document,
        request=_fixed("DELETE", lambda c: f"/api/documents/{c['document'].id}"),
        verify_main=_document_kept,
        ok_statuses=(204,),
        repeat_statuses=_GONE,
    ),
    BranchWriteCase(
        route="DELETE /api/connectors/{connector_id}",
        seed=_seed_connector,
        request=_fixed("DELETE", lambda c: f"/api/connectors/{c['connector'].id}"),
        verify_main=_connector_kept,
        ok_statuses=(204,),
        repeat_statuses=(404,),
    ),
    BranchWriteCase(
        route="DELETE /api/spreadsheet-workspaces/{workspace_id}",
        seed=_seed_tabular,
        request=_fixed("DELETE", lambda c: f"/api/spreadsheet-workspaces/{c['sheet'].id}"),
        verify_main=_sheet_kept,
        ok_statuses=(204,),
        repeat_statuses=_GONE,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="DELETE /api/app-workspaces/{workspace_id}",
        seed=_seed_tabular,
        request=_fixed("DELETE", lambda c: f"/api/app-workspaces/{c['app'].id}"),
        verify_main=_app_kept,
        ok_statuses=(204,),
        repeat_statuses=_GONE,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="POST /api/ontology/tabular/mappings/{mapping_id}/retire",
        seed=_seed_tabular,
        request=_fixed(
            "POST",
            lambda c: f"/api/ontology/tabular/mappings/{c['mapping'].id}/retire",
            {"confirm_mapping_name": "Coins"},
        ),
        verify_main=_mapping_kept,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="POST /api/ontology/tabular/mappings/{mapping_id}/pause",
        seed=_seed_tabular,
        request=_fixed("POST", lambda c: f"/api/ontology/tabular/mappings/{c['mapping'].id}/pause"),
        verify_main=_mapping_paused_in_branch,
        prepare=_native_tables,
    ),
]
