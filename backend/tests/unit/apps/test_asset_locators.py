"""Tests for the shared sub-asset locator contract."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent._citation_refs import parse_asset_refs
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity
from backend.modules.asset_locators import (
    LocatorValidationError,
    datatable_cell_locator,
    datatable_row_locator,
    explicit_locator_kinds,
    format_locator_breadcrumb,
    validate_asset_locator,
    validate_locator_references,
    validated_datatable_row_locator,
)
from backend.modules.assets import AssetKind

pytestmark = pytest.mark.unit


def test_every_asset_kind_has_explicit_locator_grammar() -> None:
    assert explicit_locator_kinds() == frozenset(AssetKind)


def test_datatable_cell_locator_matches_generic_validation() -> None:
    transaction_id = uuid.uuid4()
    expected = validate_asset_locator(
        AssetKind.DATATABLE,
        {
            "row_key": "row-42",
            "identity": {"game_id": "G42"},
            "cell": {"row_key": "row-42", "column": "team_id"},
            "transaction_id": str(transaction_id),
        },
    )

    assert datatable_cell_locator(
        row_key="row-42",
        identity={"game_id": "G42"},
        columns=["team_id"],
        transaction_id=transaction_id,
    ) == expected


def test_datatable_cell_locator_retains_payload_guards() -> None:
    with pytest.raises(LocatorValidationError, match="valid column name"):
        datatable_cell_locator(
            row_key="row-42",
            identity={"game_id": "G42"},
            columns=["bad\x00column"],
        )


def test_datatable_cell_locator_omits_empty_columns() -> None:
    assert datatable_cell_locator(
        row_key="row-42",
        identity={"game_id": "G42"},
        columns=[],
    ) == {
        "row_key": "row-42",
        "identity": {"game_id": "G42"},
    }


def test_validated_datatable_row_locator_reuses_strict_row_validation() -> None:
    transaction_id = uuid.uuid4()
    row = validated_datatable_row_locator(
        row_key="row-42",
        identity={"game_id": "G42"},
        transaction_id=transaction_id,
    )

    assert row.for_columns(["team_id"]) == datatable_cell_locator(
        row_key="row-42",
        identity={"game_id": "G42"},
        columns=["team_id"],
        transaction_id=transaction_id,
    )
    with pytest.raises(LocatorValidationError, match="valid column name"):
        row.for_columns(["bad\x00column"])


def test_validated_datatable_row_locator_retains_combined_size_guard() -> None:
    row = validated_datatable_row_locator(
        row_key="row-42",
        identity={f"id_{index}": "x" * 30 for index in range(80)},
    )

    with pytest.raises(LocatorValidationError, match="maximum is 4096"):
        row.for_columns(["x" * 128 for _ in range(20)])


def test_generic_asset_locator_is_not_a_non_empty_escape_hatch() -> None:
    with pytest.raises(LocatorValidationError, match="unsupported field"):
        validate_asset_locator(AssetKind.ONTOLOGY_WORKSPACE, {"asset": True})


def test_document_locator_supports_paragraph_chunk_and_span() -> None:
    chunk_id = uuid.uuid4()

    assert validate_asset_locator(
        AssetKind.DOCUMENT,
        {
            "paragraph_id": 8,
            "chunk_id": str(chunk_id),
            "chunk_index": 2,
            "start_offset": 120,
            "end_offset": 180,
        },
    ) == {
        "paragraph_id": 8,
        "chunk_id": str(chunk_id),
        "chunk_index": 2,
        "start_offset": 120,
        "end_offset": 180,
    }

    assert (
        format_locator_breadcrumb(
            AssetKind.DOCUMENT,
            {"paragraph_id": 8, "start_offset": 120, "end_offset": 180},
        )
        == "Document > paragraph 8 > chars 120-180"
    )


def test_document_locator_supports_provider_json_pointer() -> None:
    locator = validate_asset_locator(
        AssetKind.DOCUMENT,
        {"json_pointer": "/response/results/0"},
    )

    assert locator == {"json_pointer": "/response/results/0"}
    assert (
        format_locator_breadcrumb(AssetKind.DOCUMENT, locator)
        == "Document > JSON /response/results/0"
    )


def test_datatable_locator_supports_rows_columns_cells_and_existing_row_key() -> None:
    locator = validate_asset_locator(
        AssetKind.DATATABLE,
        {
            "row_ids": [42],
            "columns": ["risk_score"],
            "cell": {"row_id": 42, "column": "risk_score"},
        },
    )

    assert locator == {
        "row_ids": [42],
        "columns": ["risk_score"],
        "cell": {"row_id": 42, "column": "risk_score"},
    }
    assert format_locator_breadcrumb(AssetKind.DATATABLE, locator) == "Table > row 42 > risk_score"
    assert datatable_row_locator(row_key="acct:1", identity={"account_id": "A-1"}) == {
        "row_key": "acct:1",
        "identity": {"account_id": "A-1"},
    }


def test_entity_locator_supports_property_and_relationship_property() -> None:
    rel_id = uuid.uuid4()

    locator = validate_asset_locator(
        AssetKind.ENTITY,
        {"property": "risk_score", "relationship_id": str(rel_id)},
    )

    assert locator == {
        "property": "risk_score",
        "relationship_id": str(rel_id),
    }
    assert (
        format_locator_breadcrumb(AssetKind.ENTITY, locator)
        == f"Entity > risk_score > relationship {str(rel_id)[:8]}"
    )


def test_relationship_locator_supports_property_granularity() -> None:
    locator = validate_asset_locator(
        AssetKind.RELATIONSHIP,
        {"property": "valid_from"},
    )

    assert locator == {"property": "valid_from"}
    assert format_locator_breadcrumb(AssetKind.RELATIONSHIP, locator) == (
        "Relationship > valid_from"
    )


def test_operation_locator_preserves_observer_identity() -> None:
    run_id = uuid.uuid4()
    observer_id = uuid.uuid4()

    locator = validate_asset_locator(
        AssetKind.ONTOLOGY_OPERATION,
        {
            "kind": "external_task_observation",
            "operation_run_id": str(run_id),
            "effect_index": 7,
            "observer_entity_id": str(observer_id),
        },
    )

    assert locator == {
        "kind": "external_task_observation",
        "operation_run_id": str(run_id),
        "effect_index": 7,
        "observer_entity_id": str(observer_id),
    }

    with pytest.raises(LocatorValidationError, match="observer_entity_id"):
        validate_asset_locator(
            AssetKind.ONTOLOGY_OPERATION,
            {
                "operation_run_id": str(run_id),
                "observer_entity_id": "not-a-uuid",
            },
        )


def test_model_locator_preserves_exact_inference_evidence() -> None:
    version_id = uuid.uuid4()
    deployment_id = uuid.uuid4()
    request_id = uuid.uuid4()
    locator = validate_asset_locator(
        AssetKind.MODEL,
        {
            "kind": "model_inference_request",
            "model_version_id": str(version_id),
            "deployment_id": str(deployment_id),
            "request_id": str(request_id),
            "input_sha256": "a" * 64,
            "output_sha256": "b" * 64,
        },
    )

    assert locator == {
        "kind": "model_inference_request",
        "model_version_id": str(version_id),
        "deployment_id": str(deployment_id),
        "request_id": str(request_id),
        "input_sha256": "a" * 64,
        "output_sha256": "b" * 64,
    }


def test_locator_rejects_malformed_and_oversized_payloads() -> None:
    with pytest.raises(LocatorValidationError, match="unsupported field"):
        validate_asset_locator(AssetKind.DOCUMENT, {"unknown": "x"})

    with pytest.raises(LocatorValidationError, match="end_offset"):
        validate_asset_locator(
            AssetKind.DOCUMENT,
            {"start_offset": 20, "end_offset": 10},
        )

    with pytest.raises(LocatorValidationError, match="maximum"):
        validate_asset_locator(
            AssetKind.DATATABLE,
            {"row_ids": list(range(101))},
        )


def test_asset_ref_parser_drops_bad_locator_without_dropping_source() -> None:
    asset_id = uuid.uuid4()

    parsed = parse_asset_refs(
        [
            {
                "kind": "document",
                "id": str(asset_id),
                "edge_type": "quotes_from",
                "locator": {"start_offset": 10, "end_offset": 5},
            }
        ]
    )

    assert len(parsed) == 1
    assert parsed[0].kind == AssetKind.DOCUMENT
    assert parsed[0].id == asset_id
    assert parsed[0].edge_type == "quotes_from"
    assert parsed[0].locator is None


def test_reference_validation_rejects_cross_asset_document_chunk(
    db_session: Session,
    project: Project,
) -> None:
    doc = Document(project_id=project.id, title="A", source_path="/a", chunk_count=1)
    other = Document(project_id=project.id, title="B", source_path="/b", chunk_count=1)
    db_session.add_all([doc, other])
    db_session.flush()
    chunk = DocumentChunk(document_id=other.id, chunk_index=0, content="hello")
    db_session.add(chunk)
    db_session.flush()

    with pytest.raises(LocatorValidationError, match="does not belong"):
        validate_locator_references(
            db_session,
            kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            locator={"chunk_id": str(chunk.id)},
            tenant_id=doc.tenant_id,
        )


def test_reference_validation_accepts_network_workspace_pin_locator(
    db_session: Session,
    project: Project,
) -> None:
    workspace = NetworkWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Network",
        source_type="entities",
    )
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Alice",
        aliases=[],
        properties={},
        mention_count=1,
        source_documents=[],
        context_summary="",
    )
    db_session.add_all([workspace, entity])
    db_session.flush()
    pin = NetworkWorkspaceEntity(
        tenant_id=project.tenant_id,
        workspace_id=workspace.id,
        entity_id=entity.id,
    )
    db_session.add(pin)
    db_session.flush()

    assert validate_locator_references(
        db_session,
        kind=AssetKind.NETWORK_WORKSPACE,
        asset_id=workspace.id,
        locator={"pin_id": str(pin.id), "entity_id": str(entity.id)},
        tenant_id=workspace.tenant_id,
    ) == {"entity_id": str(entity.id), "pin_id": str(pin.id)}


def test_reference_validation_rejects_cross_network_workspace_pin(
    db_session: Session,
    project: Project,
) -> None:
    workspace_a = NetworkWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="A",
        source_type="entities",
    )
    workspace_b = NetworkWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="B",
        source_type="entities",
    )
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Alice",
        aliases=[],
        properties={},
        mention_count=1,
        source_documents=[],
        context_summary="",
    )
    db_session.add_all([workspace_a, workspace_b, entity])
    db_session.flush()
    pin = NetworkWorkspaceEntity(
        tenant_id=project.tenant_id,
        workspace_id=workspace_b.id,
        entity_id=entity.id,
    )
    db_session.add(pin)
    db_session.flush()

    with pytest.raises(LocatorValidationError, match="pin_id does not belong"):
        validate_locator_references(
            db_session,
            kind=AssetKind.NETWORK_WORKSPACE,
            asset_id=workspace_a.id,
            locator={"pin_id": str(pin.id), "entity_id": str(entity.id)},
            tenant_id=workspace_a.tenant_id,
        )


def test_app_workspace_locator_format_omits_empty_detail() -> None:
    assert format_locator_breadcrumb(AssetKind.APP_WORKSPACE, {}) is None
    assert (
        format_locator_breadcrumb(AssetKind.APP_WORKSPACE, {"path": "src/App.tsx"})
        == "App > src/App.tsx"
    )
    assert (
        format_locator_breadcrumb(AssetKind.APP_WORKSPACE, {"dependency": "react"}) == "App > react"
    )
