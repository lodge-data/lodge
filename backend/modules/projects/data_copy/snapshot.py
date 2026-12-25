"""Read the data a template project holds that a person put there, ready to copy.

A template copy reproduces data by its origin. What a copied pipeline or
mapping produces, the copy's own first run produces again, so it is not read
here. What a person put into the template is read: uploaded files and
documents, records and links asserted by hand with their dated values and
document citations, rows of uploaded tables, map overlays drawn from uploaded
images, and the folders all of it sits in. Rows of tables a connector filled
are copied frozen by the definition copy's table step (see
``definition_copy.template``).

Everything is read on the template's main line (no branch rows), in the
template's own tenant. Archived and deleted rows are left behind, and so is
anything in the Library trash.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.assets.folders import AssetFolder, AssetFolderPlacement
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.file_asset import FUNCTION_OUTPUT_FILE_SOURCE, FileAsset
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.geo_raster_overlays import GeoRasterOverlay
from backend.models.knowledge.identity_resolution_identity import EntityIdentifierClaim
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.projectors import GRAPH_FACT_MANUAL_PROJECTOR_ID

#: Folder kind of a shared Library folder. A person's own "My files" folder
#: belongs to the template's author, so what sits in it lands at the root.
SHARED_FOLDER_KIND = "folder"


@dataclass
class TemplateData:
    """The rows a template's data copy creates, keyed by their template ids."""

    files: list[FileAsset] = field(default_factory=list)
    documents: list[Document] = field(default_factory=list)
    #: Chunk ids per document, in chunk order. Citations name chunks by id.
    chunk_ids: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    entities: list[Entity] = field(default_factory=list)
    claims: list[EntityIdentifierClaim] = field(default_factory=list)
    profiles: list[EntityProfile] = field(default_factory=list)
    relationships: list[EntityRelationship] = field(default_factory=list)
    observations: list[EntityTimeSeriesObservation] = field(default_factory=list)
    citations: list[OntologyPropertyProvenance] = field(default_factory=list)
    overlays: list[GeoRasterOverlay] = field(default_factory=list)
    #: Library asset kind and shared-folder path (names from the root down)
    #: of every template asset placed below the root, by template id.
    folder_paths: dict[uuid.UUID, tuple[str, tuple[str, ...]]] = field(default_factory=dict)

    def copied_ids(self) -> list[uuid.UUID]:
        """Template ids whose copies get their ids up front, so references to them remap.

        Relationships and overlays get their ids from their own services and
        are named by their endpoints and keys, never by id, in a definition.
        """
        chunks = [chunk for ids in self.chunk_ids.values() for chunk in ids]
        return [
            *(row.id for row in self.files),
            *(row.id for row in self.documents),
            *chunks,
            *(row.id for row in self.entities),
        ]


def read_template_data(session: Session, source: Project) -> TemplateData:
    """Read what a person put into ``source``. Writes nothing."""
    with tenant_scope(source.tenant_id), selected_branch_scope(None):
        data = TemplateData()
        trashed = _trashed_asset_ids(session, source.id)
        data.files = [
            row
            for row in _main_rows(session, FileAsset, source.id)
            if row.id not in trashed
            # The copied pipeline writes its own outputs again on its first run.
            and (row.extra_metadata or {}).get("source") != FUNCTION_OUTPUT_FILE_SOURCE
            # A connector's raw sync payload: its frozen table carries the rows.
            and (row.extra_metadata or {}).get("connector_config_id") is None
            and row.blob_key
        ]
        data.documents = [
            row for row in _main_rows(session, Document, source.id) if row.id not in trashed
        ]
        data.chunk_ids = _chunk_ids(session, [row.id for row in data.documents])
        data.entities = list(
            session.exec(
                select(Entity)
                .where(Entity.project_id == source.id)
                .where(main_owned_clause(Entity))
                .where(col(Entity.archived_at).is_(None))
                .where(Entity.projector_id == GRAPH_FACT_MANUAL_PROJECTOR_ID)
                .order_by(col(Entity.created_at), col(Entity.id))
            ).all()
        )
        entity_ids = {row.id for row in data.entities}
        data.claims = [
            row
            for row in _for_entities(session, EntityIdentifierClaim, source.id, entity_ids)
            if row.revoked_at is None
        ]
        data.profiles = [
            row
            for row in _for_entities(session, EntityProfile, source.id, entity_ids)
            if row.user_overrides
        ]
        data.relationships = [
            row
            for row in _main_rows(session, EntityRelationship, source.id)
            if row.projector_id == GRAPH_FACT_MANUAL_PROJECTOR_ID
            and row.from_entity_id in entity_ids
            and row.to_entity_id in entity_ids
        ]
        data.observations = _for_entities(
            session, EntityTimeSeriesObservation, source.id, entity_ids
        )
        document_ids = {row.id for row in data.documents}
        data.citations = [
            row
            for row in _for_entities(session, OntologyPropertyProvenance, source.id, entity_ids)
            if row.source_kind == AssetKind.DOCUMENT.value
            and row.document_id in document_ids
            and row.status == "active"
        ]
        file_ids = {row.id for row in data.files}
        data.overlays = [
            row
            for row in session.exec(
                select(GeoRasterOverlay)
                .where(GeoRasterOverlay.project_id == source.id)
                .order_by(col(GeoRasterOverlay.draw_order), col(GeoRasterOverlay.key))
            ).all()
            # An overlay drawn from a pipeline's image is published again by that pipeline.
            if row.source_file_id in file_ids
            and (row.entity_id is None or row.entity_id in entity_ids)
        ]
        data.folder_paths = _folder_paths(session, source.id)
    return data


def _main_rows(session: Session, model, project_id: uuid.UUID):
    query = select(model).where(model.project_id == project_id).where(main_owned_clause(model))
    if hasattr(model, "archived_at"):
        query = query.where(col(model.archived_at).is_(None))
    if hasattr(model, "deleted_at"):
        query = query.where(col(model.deleted_at).is_(None))
    return list(session.exec(query.order_by(col(model.created_at), col(model.id))).all())


def _for_entities(session: Session, model, project_id: uuid.UUID, entity_ids: set[uuid.UUID]):
    if not entity_ids:
        return []
    return list(
        session.exec(
            select(model)
            .where(model.project_id == project_id)
            .where(main_owned_clause(model))
            .where(col(model.entity_id).in_(entity_ids))
            .order_by(col(model.created_at), col(model.id))
        ).all()
    )


def _chunk_ids(session: Session, document_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
    found: dict[uuid.UUID, list[uuid.UUID]] = {document_id: [] for document_id in document_ids}
    if not document_ids:
        return found
    rows = session.exec(
        select(DocumentChunk.document_id, DocumentChunk.id)
        .where(col(DocumentChunk.document_id).in_(document_ids))
        .order_by(
            col(DocumentChunk.document_id), col(DocumentChunk.chunk_index), col(DocumentChunk.id)
        )
    ).all()
    for document_id, chunk_id in rows:
        found[document_id].append(chunk_id)
    return found


def _trashed_asset_ids(session: Session, project_id: uuid.UUID) -> set[uuid.UUID]:
    return set(
        session.exec(
            select(AssetFolderPlacement.logical_asset_id)
            .where(AssetFolderPlacement.project_id == project_id)
            .where(
                col(AssetFolderPlacement.trashed_at).is_not(None)
                | col(AssetFolderPlacement.purged_at).is_not(None)
            )
        ).all()
    )


def _folder_paths(
    session: Session, project_id: uuid.UUID
) -> dict[uuid.UUID, tuple[str, tuple[str, ...]]]:
    """The shared-folder path of every asset placed below the Library root."""
    folders = {
        row.id: row
        for row in session.exec(
            select(AssetFolder)
            .where(AssetFolder.project_id == project_id)
            .where(col(AssetFolder.trashed_at).is_(None))
            .where(col(AssetFolder.purged_at).is_(None))
        ).all()
    }

    def path_of(folder_id: uuid.UUID) -> tuple[str, ...] | None:
        names: list[str] = []
        seen: set[uuid.UUID] = set()
        current = folders.get(folder_id)
        while current is not None and current.parent_id is not None:
            if current.id in seen or current.kind != SHARED_FOLDER_KIND:
                return None
            seen.add(current.id)
            names.append(current.name)
            current = folders.get(current.parent_id)
        if current is None:
            return None
        return tuple(reversed(names))

    placed = session.exec(
        select(AssetFolderPlacement)
        .where(AssetFolderPlacement.project_id == project_id)
        .where(col(AssetFolderPlacement.trashed_at).is_(None))
        .where(col(AssetFolderPlacement.purged_at).is_(None))
    ).all()
    paths: dict[uuid.UUID, tuple[str, tuple[str, ...]]] = {}
    for placement in placed:
        path = path_of(placement.folder_id)
        if path:  # Empty is the Library root; None is outside the shared tree.
            paths[placement.logical_asset_id] = (placement.asset_kind, path)
    return paths


__all__ = ["TemplateData", "read_template_data"]
