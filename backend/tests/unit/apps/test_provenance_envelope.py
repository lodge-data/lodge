"""Tests for the canonical provenance envelope contract."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edges import (
    EMITTER_KIND_AGENT,
    EmitterEnvelope,
)
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge, record_materialization
from backend.modules.lineage.service import CitationSource, record_citations
from backend.modules.provenance import (
    MAX_PROVENANCE_ASSET_REFS,
    MAX_PROVENANCE_ENVELOPE_BYTES,
    PROVENANCE_ENVELOPE_KEY,
    PROVENANCE_ENVELOPE_SCHEMA,
    ProvenanceValidationError,
    build_provenance_envelope,
    provenance_asset_ref,
)

pytestmark = pytest.mark.unit


def _document(session: Session, project: Project, asset_id: uuid.UUID) -> None:
    session.add(
        Document(
            id=asset_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Provenance source",
            source_path=f"/test/{asset_id}",
        )
    )


def _datatable(session: Session, project: Project, asset_id: uuid.UUID) -> None:
    session.add(
        DataTable(
            id=asset_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Provenance output",
            pg_table_name=f"data_{asset_id.hex}",
        )
    )


def _entity(session: Session, project: Project, asset_id: uuid.UUID) -> None:
    session.add(
        Entity(
            id=asset_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Provenance entity {asset_id}",
        )
    )


def test_envelope_builder_pins_schema_actor_emitter_and_locators() -> None:
    user_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    source_id = uuid.uuid4()
    output_id = uuid.uuid4()

    envelope = build_provenance_envelope(
        input_assets=[
            provenance_asset_ref(
                AssetKind.DOCUMENT,
                source_id,
                locator={"paragraph_id": 4},
                role="test input",
            )
        ],
        output_assets=[
            provenance_asset_ref(
                AssetKind.ENTITY,
                output_id,
                locator={"property": "risk_score"},
                role="test output",
            )
        ],
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_AGENT,
            user_id=user_id,
            model_id="claude-opus-4-7",
            conversation_id=conversation_id,
            tool_name="entity_extract",
            turn_index=3,
        ),
        code_hash="sha256:abc",
        config_hash="sha256:def",
    )

    assert envelope["schema"] == PROVENANCE_ENVELOPE_SCHEMA
    assert envelope["actor"] == {"user_id": str(user_id)}
    assert envelope["emitter"] == {
        "kind": EMITTER_KIND_AGENT,
        "model_id": "claude-opus-4-7",
        "conversation_id": str(conversation_id),
        "tool_name": "entity_extract",
        "turn_index": 3,
    }
    assert envelope["input_assets"] == [
        {
            "kind": "document",
            "id": str(source_id),
            "locator": {"paragraph_id": 4},
        }
    ]
    assert envelope["output_assets"] == [
        {
            "kind": "entity",
            "id": str(output_id),
            "locator": {"property": "risk_score"},
        }
    ]
    assert envelope["code"] == {
        "code_hash": "sha256:abc",
        "config_hash": "sha256:def",
    }


def test_envelope_builder_rejects_malformed_locators_and_unbounded_refs() -> None:
    with pytest.raises(Exception, match="end_offset"):
        provenance_asset_ref(
            AssetKind.DOCUMENT,
            uuid.uuid4(),
            locator={"start_offset": 40, "end_offset": 10},
            role="bad input",
        )

    refs = [
        provenance_asset_ref(AssetKind.DOCUMENT, uuid.uuid4())
        for _ in range(MAX_PROVENANCE_ASSET_REFS)
    ]
    with pytest.raises(ProvenanceValidationError, match="asset references"):
        build_provenance_envelope(
            input_assets=refs,
            output_assets=[provenance_asset_ref(AssetKind.ENTITY, uuid.uuid4())],
        )


def test_record_edge_attaches_provenance_without_mutating_metadata(
    db_session: Session,
    project: Project,
) -> None:
    metadata = {
        "transform_id": "t-1",
        PROVENANCE_ENVELOPE_KEY: {"schema": "spoofed"},
    }
    upstream_id = uuid.uuid4()
    downstream_id = uuid.uuid4()
    _datatable(db_session, project, upstream_id)
    _entity(db_session, project, downstream_id)
    db_session.flush()

    edge = record_edge(
        db_session,
        upstream_kind=AssetKind.DATATABLE,
        upstream_id=upstream_id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=downstream_id,
        edge_type="derived_from",
        edge_metadata=metadata,
        locator={"row_ids": [7]},
        downstream_locator={"property": "risk_score"},
        emitter=EmitterEnvelope(tool_name="tabular_materialize", run_id=uuid.uuid4()),
        tenant_id=project.tenant_id,
    )

    assert metadata == {
        "transform_id": "t-1",
        PROVENANCE_ENVELOPE_KEY: {"schema": "spoofed"},
    }
    assert edge.edge_metadata is not None
    assert edge.edge_metadata["transform_id"] == "t-1"
    envelope = edge.edge_metadata[PROVENANCE_ENVELOPE_KEY]
    assert envelope["schema"] == PROVENANCE_ENVELOPE_SCHEMA
    assert envelope["input_assets"] == [
        {
            "kind": "datatable",
            "id": str(upstream_id),
            "locator": {"row_ids": [7]},
        }
    ]
    assert envelope["output_assets"] == [
        {
            "kind": "entity",
            "id": str(downstream_id),
            "locator": {"property": "risk_score"},
        }
    ]
    assert envelope["processing_run"]["id"]
    assert envelope["emitter"]["tool_name"] == "tabular_materialize"


def test_record_citations_bridges_target_locator_into_output_ref(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    source_id = uuid.uuid4()
    target_id = uuid.uuid4()
    _document(db_session, project, source_id)
    _entity(db_session, project, target_id)
    db_session.flush()
    recorded = record_citations(
        db_session,
        target_kind=AssetKind.ENTITY,
        target_id=target_id,
        target_locator={"property": "employer"},
        sources=[
            CitationSource(
                kind=AssetKind.DOCUMENT,
                id=source_id,
                locator={"paragraph_id": 9},
                edge_type="quotes_from",
            )
        ],
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_AGENT,
            user_id=admin_user.id,
            tool_name="write_entity",
        ),
        tenant_id=project.tenant_id,
    )

    assert len(recorded) == 1
    envelope = recorded[0].edge_metadata[PROVENANCE_ENVELOPE_KEY]
    assert envelope["input_assets"][0]["locator"] == {"paragraph_id": 9}
    assert envelope["output_assets"][0] == {
        "kind": "entity",
        "id": str(target_id),
        "locator": {"property": "employer"},
    }


def test_record_materialization_attaches_upstream_and_output_envelope(
    db_session: Session,
    project: Project,
) -> None:
    upstream_id = uuid.uuid4()
    output_id = uuid.uuid4()
    _document(db_session, project, upstream_id)
    _datatable(db_session, project, output_id)
    run = PipelineRun(
        id=uuid.uuid4(),
        project_id=project.id,
        pipeline_type="ingest",
        status="succeeded",
    )
    db_session.add(run)
    db_session.flush()
    record_edge(
        db_session,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=upstream_id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=output_id,
        edge_type="produces",
        locator={"paragraph_id": 2},
        tenant_id=project.tenant_id,
    )

    event = record_materialization(
        db_session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=output_id,
        run_id=run.id,
        metadata={"memo_signature": "abc"},
        tenant_id=project.tenant_id,
    )

    assert event.metadata_json is not None
    assert event.metadata_json["memo_signature"] == "abc"
    envelope = event.metadata_json[PROVENANCE_ENVELOPE_KEY]
    assert envelope["input_assets"] == [
        {
            "kind": "document",
            "id": str(upstream_id),
            "locator": {"paragraph_id": 2},
        }
    ]
    assert envelope["output_assets"] == [
        {
            "kind": "datatable",
            "id": str(output_id),
        }
    ]
    assert envelope["processing_run"] == {"id": str(run.id)}


def test_record_materialization_summarizes_high_fan_in_inputs(
    db_session: Session,
    project: Project,
) -> None:
    output_id = uuid.uuid4()
    _datatable(db_session, project, output_id)
    upstream_count = MAX_PROVENANCE_ASSET_REFS + 2
    source_ids = [uuid.uuid4() for _ in range(upstream_count)]
    for source_id in source_ids:
        _document(db_session, project, source_id)
    db_session.flush()
    for source_id in source_ids:
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source_id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=output_id,
            edge_type="produces",
            tenant_id=project.tenant_id,
        )

    event = record_materialization(
        db_session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=output_id,
        tenant_id=project.tenant_id,
    )

    envelope = event.metadata_json[PROVENANCE_ENVELOPE_KEY]
    # The output asset consumes one ref slot, so materialization keeps
    # the first MAX-1 upstreams and records the remainder explicitly.
    assert len(envelope["input_assets"]) == MAX_PROVENANCE_ASSET_REFS - 1
    assert envelope["input_assets_omitted_count"] == upstream_count - (
        MAX_PROVENANCE_ASSET_REFS - 1
    )


def test_envelope_builder_compacts_verbose_input_refs_to_fit_byte_cap() -> None:
    input_refs = [
        provenance_asset_ref(
            AssetKind.DATATABLE,
            uuid.uuid4(),
            locator={
                "row_ids": [index],
                "columns": [f"very_long_column_name_{index}_{column:03d}" for column in range(40)],
            },
        )
        for index in range(MAX_PROVENANCE_ASSET_REFS - 1)
    ]

    envelope = build_provenance_envelope(
        input_assets=input_refs,
        output_assets=[provenance_asset_ref(AssetKind.DATATABLE, uuid.uuid4())],
    )

    assert len(envelope["input_assets"]) == len(input_refs)
    assert envelope["input_asset_locators_omitted_count"] == len(input_refs)
    assert all("locator" not in ref for ref in envelope["input_assets"])
    assert (
        len(json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        <= MAX_PROVENANCE_ENVELOPE_BYTES
    )


def test_envelope_builder_can_drop_refs_after_locator_compaction() -> None:
    input_refs = [
        provenance_asset_ref(
            AssetKind.DATATABLE,
            uuid.uuid4(),
            locator={
                "row_ids": [index],
                "columns": [f"very_long_column_name_{index}_{column:03d}" for column in range(40)],
            },
        )
        for index in range(MAX_PROVENANCE_ASSET_REFS - 1)
    ]

    envelope = build_provenance_envelope(
        input_assets=input_refs,
        output_assets=[provenance_asset_ref(AssetKind.DATATABLE, uuid.uuid4())],
        policy_taint=[
            {
                "policy": f"policy_{index:03d}",
                "reason": "x" * 500,
            }
            for index in range(50)
        ],
    )

    assert envelope["input_asset_locators_omitted_count"] == len(input_refs)
    assert len(envelope["input_assets"]) < len(input_refs)
    assert envelope["input_assets_omitted_count"] == len(input_refs) - len(envelope["input_assets"])
    assert (
        len(json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        <= MAX_PROVENANCE_ENVELOPE_BYTES
    )
