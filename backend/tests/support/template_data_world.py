"""Data a person put into a definition-copy template, for data-copy tests.

``add_template_data`` adds to a ``TemplateWorld``: an uploaded file, a file a
pipeline step wrote, a document with its original bytes, chunks and elements,
two hand-asserted records (one with an identifier and a profile edit), a
record a pipeline produced, a link between the hand-asserted records, a dated
value, a document citation, a map overlay, a Library folder holding the
document and the file, and an app whose source names the file, the document
and a record.
"""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from PIL import Image
from sqlmodel import Session

from backend.core.auth.confined_user import project_user_principal
from backend.core.auth.database_principal import database_principal
from backend.core.files.persistence import create_file_asset
from backend.core.ingestion.source_blobs import source_blob_key
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.models.file_asset import FUNCTION_OUTPUT_FILE_SOURCE, FileAsset
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.app_workspaces.service import DEFAULT_SOURCE_FILES, create_app_workspace
from backend.modules.assets import AssetKind
from backend.modules.library.operations import ItemRef, ensure_paths, move_items
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.ontology.entity_profiles.service import update_entity_profile_overrides
from backend.modules.ontology.geo.raster_overlays import (
    RasterOverlaySettings,
    upsert_raster_overlay,
)
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.identifier_claims.manual_identifiers import (
    ManualIdentifier,
    record_manual_identifier_claims,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    start_projection_run,
)
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.modules.projects.data_copy.folders import place_new_assets_now
from backend.tests.support.definition_copy_world import TemplateWorld

UPLOADED_BYTES = b"station,temp_c\nKPTB,21.5\n"
PIPELINE_FILE_BYTES = b"modeled output"
DOCUMENT_BYTES = b"%PDF-1.4 rezoning conditions"
CHUNK_TEXTS = ("Sound goal of 52 dBA at the perimeter.", "Water use under 70,000 gallons per day.")
QUOTE = "Sound goal of 52 dBA"
FOLDER_PATH = ("Public record", "Conditions")
OVERLAY_KEY = "concept-plan"


@dataclass
class SeededData:
    uploaded_file: FileAsset
    pipeline_file: FileAsset
    document: Document
    chunk_ids: list[uuid.UUID]
    supplier: Entity
    shipment: Entity
    pipeline_record: Entity
    link: EntityRelationship


def png_bytes() -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (8, 6), (200, 30, 30, 160)).save(out, format="PNG")
    return out.getvalue()


def add_template_data(session: Session, world: TemplateWorld) -> SeededData:
    org = world.org
    project = org.project
    with tenant_scope(org.tenant_id):
        uploaded = create_file_asset(
            session,
            project_id=project.id,
            tenant_id=org.tenant_id,
            created_by=org.user.id,
            data=UPLOADED_BYTES,
            filename="weather.csv",
            content_type="text/csv",
            metadata={"source": "project_file_upload"},
        )
        pipeline_file = create_file_asset(
            session,
            project_id=project.id,
            tenant_id=org.tenant_id,
            created_by=org.user.id,
            data=PIPELINE_FILE_BYTES,
            filename="modeled.bin",
            content_type="application/octet-stream",
            metadata={
                "source": FUNCTION_OUTPUT_FILE_SOURCE,
                "managed_pipeline_definition_id": str(world.scoring.id),
            },
        )
        overlay_image = create_file_asset(
            session,
            project_id=project.id,
            tenant_id=org.tenant_id,
            created_by=org.user.id,
            data=png_bytes(),
            filename="plan.png",
            content_type="image/png",
            metadata={"source": "geo_raster_overlay", "overlay_key": OVERLAY_KEY},
        )
        document, chunk_ids = _document(session, world)
        _, envelope = start_projection_run(
            session,
            tenant_id=org.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=uuid.uuid4(),
            trigger_kind="manual_entity_create",
            projector_id=GRAPH_FACT_MANUAL_PROJECTOR_ID,
            write_scope=f"{GRAPH_FACT_MANUAL_PROJECTOR_ID}:entity:test",
            actor_id=org.user.id,
            review_status=REVIEW_STATUS_MANUAL_ASSERTED,
            stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
        )
        supplier = create_entity(
            session,
            project.id,
            "supplier",
            "Acme Metals",
            properties={"region": "Dinwiddie", "weather_file": str(uploaded.id)},
            projection_envelope=envelope,
            actor_id=org.user.id,
        )
        record_manual_identifier_claims(
            session,
            entity=supplier,
            identifiers=[ManualIdentifier("supplier_code", "ACME-1", "acme-1")],
            projection_envelope=envelope,
        )
        shipment = create_entity(
            session,
            project.id,
            "shipment",
            "Shipment 1",
            properties={"weight_kg": 12.5},
            projection_envelope=envelope,
            actor_id=org.user.id,
        )
        update_entity_profile_overrides(
            session,
            supplier,
            actor_id=org.user.id,
            authority="system",
            summary="Primary steel supplier for the site.",
        )
        link = create_relationship(
            session,
            project.id,
            shipment.id,
            supplier.id,
            "shipped_by",
            projection_envelope=envelope,
        )
        insert_entity_timeseries_observation(
            session,
            entity=supplier,
            property_name="sound_goal_dba",
            observed_at=datetime(2026, 8, 28, tzinfo=timezone.utc),
            value=52,
            value_type="number",
            evidence=f'Page 4 of "Conditions.pdf": "{QUOTE}"',
            actor_id=org.user.id,
            valid_from=datetime(2026, 8, 28, tzinfo=timezone.utc),
        )
        record_entity_property_provenance(
            session,
            project_id=project.id,
            entity_id=supplier.id,
            property_name="region",
            value="Dinwiddie",
            source_kind=AssetKind.DOCUMENT,
            source_id=document.id,
            tenant_id=org.tenant_id,
            source_locator={"page_number": 4, "chunk_id": str(chunk_ids[0])},
            document_id=document.id,
            document_chunk_id=chunk_ids[0],
            emitter={"kind": "user", "actor_id": str(org.user.id)},
            projection_envelope=envelope,
            quote=QUOTE,
            quote_verification={"status": "verified"},
        )
        _, pipeline_envelope = start_projection_run(
            session,
            tenant_id=org.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=uuid.uuid4(),
            trigger_kind="pipeline",
            projector_id="tabular_mapping_projector",
            write_scope="tabular_mapping_projector:test",
            actor_id=org.user.id,
        )
        pipeline_record = create_entity(
            session,
            project.id,
            "supplier",
            "Birch Freight",
            projection_envelope=pipeline_envelope,
            actor_id=org.user.id,
            record_creation=False,
        )
        upsert_raster_overlay(
            session,
            project=project,
            key=OVERLAY_KEY,
            overlay_settings=RasterOverlaySettings(
                label="Concept plan", bounds=(-77.59, 37.14, -77.53, 37.17), opacity=0.6
            ),
            file_asset=overlay_image,
            entity_id=supplier.id,
            actor=None,
            actor_id=org.user.id,
        )
        author = project_user_principal(org.user, project)
        place_new_assets_now(session)
        with principal_scope(database_principal(author)):
            folders = ensure_paths(session, project.id, None, ["/".join(FOLDER_PATH)], actor=author)
            move_items(
                session,
                project.id,
                [ItemRef("document", document.id), ItemRef("file", uploaded.id)],
                folders["/".join(FOLDER_PATH)],
                actor=author,
            )
        create_app_workspace(
            session,
            project_id=project.id,
            tenant_id=org.tenant_id,
            actor_id=org.user.id,
            name="Site viewer",
            description="The site and its sources.",
            source_files={
                **DEFAULT_SOURCE_FILES,
                "src/records.ts": (
                    f"export const SITE = '{supplier.id}';\n"
                    f"export const WEATHER_FILE = '{uploaded.id}';\n"
                    f"export const CONDITIONS = '{document.id}';\n"
                ),
            },
        )
        session.flush()
    return SeededData(
        uploaded_file=uploaded,
        pipeline_file=pipeline_file,
        document=document,
        chunk_ids=chunk_ids,
        supplier=supplier,
        shipment=shipment,
        pipeline_record=pipeline_record,
        link=link,
    )


def _document(session: Session, world: TemplateWorld) -> tuple[Document, list[uuid.UUID]]:
    org = world.org
    document = Document(
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        title="Conditions.pdf",
        source_path="Conditions.pdf",
        mime_type="application/pdf",
        kind="pdf",
        content_hash="conditions",
        processing_status="complete",
        chunk_count=len(CHUNK_TEXTS),
    )
    session.add(document)
    session.flush()
    key = source_blob_key(project_id=org.project.id, document_id=document.id)
    with project_storage_scope(org.tenant_id, org.project.id):
        get_object_storage().put(key, DOCUMENT_BYTES, content_type="application/pdf")
    document.original_blob_key = key
    chunk_ids = []
    for index, content in enumerate(CHUNK_TEXTS):
        chunk = DocumentChunk(
            tenant_id=org.tenant_id,
            document_id=document.id,
            chunk_index=index,
            content=content,
            token_count=8,
            metadata_json={"page_number": 4},
        )
        session.add(chunk)
        session.flush()
        chunk_ids.append(chunk.id)
        session.add(
            DocumentElement(
                tenant_id=org.tenant_id,
                document_id=document.id,
                element_index=index,
                element_id=f"el-{index}",
                element_type="NarrativeText",
                text=content,
                page_number=4,
                metadata_json={},
            )
        )
    session.add(document)
    session.flush()
    return document, chunk_ids


__all__ = ["SeededData", "add_template_data", "png_bytes"]
