"""Attach the pixels an observer captured to the object it observed.

An object in the ontology with no image is close to useless. A person cannot
tell which mug it is, and an appearance judge asked whether two observations
show the same thing has nothing to compare. The observer already pays to crop
and encode the evidence; leaving it in a column nothing renders wastes it.

Two destinations, because they answer different questions.

The **avatar** is the one image that says what this object is. It is set once,
from the first crop, and not overwritten -- an object's identity picture should
not flicker between frames as the detector's confidence wanders.

**Media** is every crop, as operational media with ``source_class="observed"``,
cited as evidence for the entity. That is the corpus a judge reasons over and
the trail a person follows to ask why the system believes two observations are
the same object.

Both use the mechanisms the operational map already uses for camera imagery, so
a crop from a webcam appears exactly where an inspection photo does.
"""

from __future__ import annotations

import base64
import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlmodel import Session, col, select

from backend.core.files import create_file_asset
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.avatars import get_avatar, set_avatar
from backend.modules.lineage.service.citations import record_citations
from backend.modules.lineage.service.types import (
    CITATION_EDGE_TYPE_EVIDENCE_FOR,
    CitationSource,
)
from backend.modules.ontology.hive.observations import HIVE_OBJECT_TYPE

# A crop is a thumbnail of one object, not a frame. Anything larger is a
# misconfigured publisher rather than evidence worth storing.
MAX_CROP_BYTES = 512 * 1024


@dataclass(frozen=True)
class CropEvidence:
    """One captured image of one resolved object."""

    entity_key: str
    observer: str
    local_id: str
    observed_at: datetime
    crop_jpeg_b64: str

    @property
    def observation_ref(self) -> str:
        source = f"{self.observer}\0{self.local_id}\0{self.observed_at.isoformat()}"
        return hashlib.sha256(source.encode()).hexdigest()


def attach_crop_evidence(
    session: Session,
    *,
    project_id: uuid.UUID,
    crops: list[CropEvidence],
    actor_id: uuid.UUID | None = None,
) -> dict[str, int]:
    """Store crops as entity media, and use the first as the object's avatar."""

    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    if not crops:
        return {"media": 0, "avatars": 0, "skipped": 0}

    entities = hive_entities_by_key(session, project_id=project_id)
    stored = avatars = skipped = 0
    requested_refs = {crop.observation_ref for crop in crops}
    reference_field = col(FileAsset.extra_metadata)["hive_observation_ref"].as_string()
    metadata_rows = session.exec(
        select(FileAsset.extra_metadata)
        .where(col(FileAsset.project_id) == project_id)
        .where(branch_scope_clause(FileAsset))
        .where(col(FileAsset.deleted_at).is_(None))
        .where(reference_field.in_(requested_refs))
    ).all()
    existing_refs = {
        str(metadata.get("hive_observation_ref"))
        for metadata in metadata_rows
        if isinstance(metadata, dict) and metadata.get("hive_observation_ref") in requested_refs
    }

    for crop in crops:
        if crop.observation_ref in existing_refs:
            continue
        entity = entities.get(crop.entity_key)
        if entity is None:
            # The observation is ingested but its entity has not materialized
            # yet. Skipping is correct: the next batch carrying this object
            # will find it, and inventing an entity here would create a second
            # identity for the same thing.
            skipped += 1
            continue
        try:
            data = base64.b64decode(crop.crop_jpeg_b64, validate=True)
        except (ValueError, TypeError):
            skipped += 1
            continue
        if not data or len(data) > MAX_CROP_BYTES or data[:2] != b"\xff\xd8":
            # Must be a real JPEG. Storing whatever arrived would put arbitrary
            # bytes from the network behind an <img> tag.
            skipped += 1
            continue

        file_asset = create_file_asset(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
            created_by=actor_id,
            data=data,
            filename=f"{crop.entity_key}-{int(crop.observed_at.timestamp())}.jpg",
            content_type="image/jpeg",
            name=f"{crop.entity_key} seen by {crop.observer}",
            metadata={
                "source": "hive:edge-observers",
                "entity_id": str(entity.id),
                "hive_observation_ref": crop.observation_ref,
                "operational_media": {
                    "caption": f"{entity.canonical_name} observed by {crop.observer}",
                    "captured_at": crop.observed_at.isoformat(),
                    "source_label": crop.observer,
                    # Observed, not simulated: a real sensor saw this.
                    "source_class": "observed",
                    "role": "single",
                },
            },
        )
        record_citations(
            session,
            target_kind=AssetKind.ENTITY,
            target_id=entity.id,
            target_locator={"property": "media"},
            sources=[
                CitationSource(
                    kind=AssetKind.FILE,
                    id=file_asset.id,
                    edge_type=CITATION_EDGE_TYPE_EVIDENCE_FOR,
                )
            ],
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_SYSTEM,
                user_id=actor_id,
            ),
            tenant_id=project.tenant_id,
            expected_project_id=project_id,
        )
        stored += 1
        existing_refs.add(crop.observation_ref)

        # The identity picture, set once. Re-setting it every batch would make
        # an object's face flicker with each frame the detector preferred.
        existing_avatar = get_avatar(
            session,
            tenant_id=project.tenant_id,
            asset_kind=AssetKind.ENTITY.value,
            asset_id=entity.id,
        )
        if existing_avatar is None:
            set_avatar(
                session,
                tenant_id=project.tenant_id,
                project_id=project_id,
                asset_kind=AssetKind.ENTITY.value,
                asset_id=entity.id,
                data=data,
                content_type="image/jpeg",
                source_ref=f"hive:{crop.observer}",
                created_by=actor_id,
            )
            avatars += 1

    return {"media": stored, "avatars": avatars, "skipped": skipped}


def hive_entities_by_key(session: Session, *, project_id: uuid.UUID) -> dict[str, Entity]:
    """Index live objects by the resolved identity that materialized them.

    Entities are named by a human-facing label, so the identity lives in the
    tabular provenance rather than the name. Looking up by name would attach a
    chair's photograph to a different chair.
    """

    rows = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.entity_type) == HIVE_OBJECT_TYPE)
        .where(branch_scope_clause(Entity))
        .where(col(Entity.archived_at).is_(None))
    ).all()
    indexed: dict[str, Entity] = {}
    for entity in rows:
        identity = ((entity.properties or {}).get("_tabular") or {}).get("identity") or {}
        key = identity.get("entity_key")
        if key:
            indexed[str(key)] = entity
    return indexed


__all__ = [
    "CropEvidence",
    "MAX_CROP_BYTES",
    "attach_crop_evidence",
    "hive_entities_by_key",
]
