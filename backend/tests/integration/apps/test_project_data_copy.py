"""Copying a template project's data, not only its definition, into a new project.

``copy_project_definition(..., with_data=True)`` must carry what a person put
into the template (uploaded files and table rows, a document with its bytes,
pages and chunks, hand-asserted records with their identifier, profile edit,
link, dated value and citation, a map overlay and the Library folder they sit
in) and leave behind what a pipeline produces. Every copied reference names
the copy, never the template.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.folders import AssetFolder, AssetFolderPlacement
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.geo_raster_overlays import GeoRasterOverlay
from backend.models.knowledge.identity_resolution_identity import EntityIdentifierClaim
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.app import AppWorkspace
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.projects.data_copy.embedding import documents_awaiting_embedding
from backend.modules.projects.definition_copy import DefinitionCopyError, copy_project_definition
from backend.tests.support.definition_copy_readback import (
    by_name,
    project_rows,
    stored_row_count,
    uuids_anywhere,
)
from backend.tests.support.definition_copy_world import (
    SHIPMENT_ROWS,
    SUPPLIER_ROWS,
    Org,
    TemplateWorld,
    build_template,
    make_org,
)
from backend.tests.support.self_serve_signup import configure_self_serve_signup
from backend.tests.support.template_data_world import (
    CHUNK_TEXTS,
    DOCUMENT_BYTES,
    FOLDER_PATH,
    OVERLAY_KEY,
    QUOTE,
    UPLOADED_BYTES,
    SeededData,
    add_template_data,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


@pytest.fixture(autouse=True)
def _storage_metering_inside_the_test_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_self_serve_signup(monkeypatch)


@pytest.fixture
def template(db_session: Session) -> tuple[TemplateWorld, SeededData]:
    world = build_template(db_session, make_org(db_session, "Template"))
    data = add_template_data(db_session, world)
    db_session.commit()
    return world, data


@pytest.fixture
def target(db_session: Session) -> Org:
    org = make_org(db_session, "Customer")
    db_session.commit()
    return org


def _copy(session: Session, world: TemplateWorld, target: Org):
    report = copy_project_definition(
        session,
        source_project_id=world.org.project.id,
        target_project=target.project,
        actor_id=target.user.id,
        with_data=True,
    )
    session.commit()
    return report


def _blob(org: Org, key: str) -> bytes:
    with project_storage_scope(org.tenant_id, org.project.id):
        return get_object_storage().get(key)


def _template_data_ids(session: Session, world: TemplateWorld, data: SeededData) -> set:
    ids = {
        world.org.project.id,
        data.uploaded_file.id,
        data.pipeline_file.id,
        data.document.id,
        data.supplier.id,
        data.shipment.id,
        data.pipeline_record.id,
        data.link.id,
        *data.chunk_ids,
    }
    with tenant_scope(world.org.tenant_id), selected_branch_scope(None):
        ids.update(row.id for row in project_rows(session, FileAsset, world.org.project.id))
        ids.update(row.id for row in project_rows(session, DataTable, world.org.project.id))
    return ids


def test_copy_with_data_carries_what_a_person_entered_and_remaps_every_reference(
    db_session: Session, template: tuple[TemplateWorld, SeededData], target: Org
) -> None:
    world, data = template
    template_ids = _template_data_ids(db_session, world, data)

    report = _copy(db_session, world, target)

    for kind, count in {
        "files": 2,
        "documents": 1,
        "entities": 2,
        "profiles": 1,
        "relationships": 1,
        "observations": 1,
        "citations": 1,
        "map_overlays": 1,
        "placed_in_folders": 2,
    }.items():
        assert report.created.get(kind) == count, kind

    project_id = target.project.id
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        files = by_name(project_rows(db_session, FileAsset, project_id), "filename")
        [document] = project_rows(db_session, Document, project_id)
        chunks = list(
            db_session.exec(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == document.id)
                .order_by(DocumentChunk.chunk_index)
            ).all()
        )
        elements = list(
            db_session.exec(
                select(DocumentElement).where(DocumentElement.document_id == document.id)
            ).all()
        )
        entities = by_name(project_rows(db_session, Entity, project_id), "canonical_name")
        [link] = project_rows(db_session, EntityRelationship, project_id)
        [observation] = project_rows(db_session, EntityTimeSeriesObservation, project_id)
        citations = [
            row
            for row in project_rows(db_session, OntologyPropertyProvenance, project_id)
            if row.document_id is not None
        ]
        [overlay] = project_rows(db_session, GeoRasterOverlay, project_id)
        tables = by_name(project_rows(db_session, DataTable, project_id), "display_name")
        apps = by_name(project_rows(db_session, AppWorkspace, project_id))

    # Files: the upload and the overlay image are copied with their bytes; the
    # file a pipeline step wrote is left for the copied pipeline to write again.
    assert set(files) == {"weather.csv", "plan.png"}
    weather = files["weather.csv"]
    assert weather.id != data.uploaded_file.id
    assert _blob(target, weather.blob_key) == UPLOADED_BYTES

    # The document keeps its bytes, chunks and elements and waits for vectors.
    assert document.id != data.document.id
    assert _blob(target, document.original_blob_key) == DOCUMENT_BYTES
    assert [chunk.content for chunk in chunks] == list(CHUNK_TEXTS)
    assert not {chunk.id for chunk in chunks} & set(data.chunk_ids)
    assert len(elements) == len(CHUNK_TEXTS)
    assert document.chunk_count == len(CHUNK_TEXTS)
    assert document.processing_status == "pending_embedding"
    with tenant_scope(target.tenant_id):
        assert documents_awaiting_embedding(db_session, project_id) == [document.id]

    # Hand-asserted records come across; the pipeline's record does not.
    assert set(entities) == {"Acme Metals", "Shipment 1"}
    supplier, shipment = entities["Acme Metals"], entities["Shipment 1"]
    assert supplier.id != data.supplier.id
    assert supplier.properties["region"] == "Dinwiddie"
    assert supplier.properties["weather_file"] == str(weather.id)
    with tenant_scope(target.tenant_id):
        [claim] = db_session.exec(
            select(EntityIdentifierClaim).where(EntityIdentifierClaim.entity_id == supplier.id)
        ).all()
        profile = db_session.exec(
            select(EntityProfile).where(EntityProfile.entity_id == supplier.id)
        ).one()
    assert (claim.namespace_name, claim.raw_value) == ("supplier_code", "ACME-1")
    assert profile.user_overrides["summary"] == "Primary steel supplier for the site."
    assert (link.from_entity_id, link.to_entity_id) == (shipment.id, supplier.id)
    assert observation.entity_id == supplier.id
    assert observation.value == 52
    [citation] = citations
    assert citation.entity_id == supplier.id
    assert citation.document_id == document.id
    assert citation.document_chunk_id == chunks[0].id
    assert citation.source_locator["chunk_id"] == str(chunks[0].id)
    assert citation.quote == QUOTE

    # The overlay draws the copied image and points at the copied record.
    assert overlay.key == OVERLAY_KEY
    assert overlay.source_file_id == files["plan.png"].id
    assert overlay.entity_id == supplier.id

    # Uploaded tables keep their rows.
    assert stored_row_count(db_session, tables["Suppliers"]) == len(SUPPLIER_ROWS)
    assert stored_row_count(db_session, tables["Shipments"]) == len(SHIPMENT_ROWS)

    # The app names the copied record, file and document.
    assert apps["Site viewer"].source_files["src/records.ts"] == (
        f"export const SITE = '{supplier.id}';\n"
        f"export const WEATHER_FILE = '{weather.id}';\n"
        f"export const CONDITIONS = '{document.id}';\n"
    )

    # The document and the upload sit in the template's folder.
    assert _folder_path(db_session, target, document.id) == FOLDER_PATH
    assert _folder_path(db_session, target, weather.id) == FOLDER_PATH

    # Nothing the copy wrote names a template id.
    copied = {
        "entities": [row.properties for row in entities.values()],
        "citation": [citation.source_locator, str(citation.document_chunk_id)],
        "observation": [observation.value, observation.source_locator],
        "files": [row.extra_metadata for row in files.values()],
        "document": document.extra_metadata,
        "app": apps["Site viewer"].source_files,
    }
    for where, value in copied.items():
        assert not uuids_anywhere(value) & template_ids, f"{where} names a template id"


def test_the_template_keeps_its_data(
    db_session: Session, template: tuple[TemplateWorld, SeededData], target: Org
) -> None:
    world, data = template
    _copy(db_session, world, target)

    with tenant_scope(world.org.tenant_id), selected_branch_scope(None):
        names = {
            row.canonical_name for row in project_rows(db_session, Entity, world.org.project.id)
        }
        files = project_rows(db_session, FileAsset, world.org.project.id)
        original = db_session.get(Document, data.document.id)
    assert names == {"Acme Metals", "Shipment 1", "Birch Freight"}
    assert len(files) == 3
    assert original is not None and original.processing_status == "complete"
    assert _blob(world.org, original.original_blob_key) == DOCUMENT_BYTES


def test_a_definition_only_copy_refuses_an_app_that_names_template_data(
    db_session: Session, template: tuple[TemplateWorld, SeededData], target: Org
) -> None:
    """Without the data, the app's file, document and record ids would point nowhere."""
    world, data = template
    with pytest.raises(DefinitionCopyError) as refused:
        copy_project_definition(
            db_session,
            source_project_id=world.org.project.id,
            target_project=target.project,
            actor_id=target.user.id,
        )
    db_session.rollback()

    assert "app 'Site viewer' refers to a document" in str(refused.value)
    assert str(data.document.id) in str(refused.value)
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        assert project_rows(db_session, Entity, target.project.id) == []
        assert project_rows(db_session, FileAsset, target.project.id) == []
        assert project_rows(db_session, Document, target.project.id) == []
        assert project_rows(db_session, DataTable, target.project.id) == []


def _folder_path(session: Session, org: Org, asset_id: uuid.UUID) -> tuple[str, ...]:
    with tenant_scope(org.tenant_id):
        placement = session.exec(
            select(AssetFolderPlacement)
            .where(AssetFolderPlacement.project_id == org.project.id)
            .where(AssetFolderPlacement.logical_asset_id == asset_id)
        ).one()
        path: list[str] = []
        folder_id: uuid.UUID | None = placement.folder_id
        while folder_id is not None:
            folder = session.get(AssetFolder, folder_id)
            assert folder is not None
            if folder.parent_id is None:
                break  # The project's root folder is not part of the path.
            path.insert(0, folder.name)
            folder_id = folder.parent_id
    return tuple(path)
