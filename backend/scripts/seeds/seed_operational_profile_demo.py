"""Attach deterministic, inspectable media to the operational map seed entity.

The images are ordinary project Files and the attachment is an ``evidence_for``
citation into the entity's ``media`` property. Re-running is idempotent: the
file names and citation edge uniqueness are stable.

Usage:
    uv run python -m backend.scripts.seeds.seed_operational_profile_demo \
        --project-id <uuid>
"""

# The inline SVG is intentionally readable as an image document; wrapping its
# element attributes would make the fixture harder to inspect without changing
# runtime behavior.
# ruff: noqa: E501

from __future__ import annotations

import argparse
import uuid
from io import BytesIO

from PIL import Image, ImageDraw
from sqlmodel import Session, col, select

import backend.modules.ontology  # noqa: F401 -- preserve registry import order
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.files import create_file_asset
from backend.models.assets.edges import (
    EMITTER_KIND_USER_DIRECT,
    AssetEdge,
    EmitterEnvelope,
)
from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.citations import record_citations
from backend.modules.lineage.service.types import (
    CITATION_EDGE_TYPE_EVIDENCE_FOR,
    CitationSource,
)
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from backend.scripts.seeds.seed_media_assets import operational_video_bytes

ENTITY_NAME = "Seed Truck (placed)"
MEDIA_FILES = (
    (
        "seed-truck-comparison-before.png",
        "Seed Truck site overview",
        "Site overview",
        "Golden operations yard · west approach",
        "#0ea5e9",
        "before",
        "Yard inspection · August 11",
        "2026-08-11T20:45:00-05:00",
    ),
    (
        "seed-truck-comparison-after.png",
        "Seed Truck inspection evidence",
        "Inspection evidence",
        "Cargo seal verified · bay 04",
        "#0ea5e9",
        "after",
        "Yard inspection · August 11",
        "2026-08-11T21:07:15-05:00",
    ),
)


SITE_LATITUDE = 39.7555
SITE_LONGITUDE = -105.2211
SITE_FOOTPRINT = (
    (SITE_LONGITUDE - 0.0016, SITE_LATITUDE - 0.0010),
    (SITE_LONGITUDE + 0.0016, SITE_LATITUDE - 0.0010),
    (SITE_LONGITUDE + 0.0016, SITE_LATITUDE + 0.0010),
    (SITE_LONGITUDE - 0.0016, SITE_LATITUDE + 0.0010),
)


def _png(title: str, detail: str, accent: str, role: str) -> bytes:
    image = Image.new("RGB", (1280, 720), "#111827")
    draw = ImageDraw.Draw(image)
    draw.polygon(
        [(0, 520), (270, 370), (510, 420), (760, 250), (1280, 310), (1280, 720), (0, 720)],
        fill="#1f2937",
    )
    draw.line([(0, 555), (300, 405), (535, 458), (785, 290), (1280, 345)], fill="#475569", width=54)
    draw.rounded_rectangle((740, 355, 990, 460), radius=16, fill=accent)
    draw.ellipse((775, 434, 827, 486), fill="#020617", outline="#e2e8f0", width=10)
    draw.ellipse((910, 434, 962, 486), fill="#020617", outline="#e2e8f0", width=10)
    draw.line(
        [(705, 355), (775, 355), (820, 283), (912, 283), (982, 355)], fill="#e2e8f0", width=18
    )
    draw.ellipse((720, 263, 1010, 553), outline=accent, width=6)
    if role == "after":
        # A new container beside bay 04 is the seeded, verifiable change.
        draw.rounded_rectangle((1015, 365, 1165, 475), radius=10, fill="#ef4444")
        draw.rectangle((1040, 390, 1140, 450), outline="#f8fafc", width=8)
    draw.text((64, 72), title, fill="#f8fafc")
    draw.text((64, 112), detail, fill="#cbd5e1")
    draw.text((64, 665), "OPERATIONAL MAP SEED · YARD CAMERA 04", fill=accent)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _existing_file(session: Session, project_id: uuid.UUID, filename: str) -> FileAsset | None:
    return session.exec(
        select(FileAsset)
        .where(col(FileAsset.project_id) == project_id)
        .where(col(FileAsset.filename) == filename)
        .where(col(FileAsset.deleted_at).is_(None))
    ).first()


def seed_operational_profile(session: Session, project: Project) -> tuple[Entity, list[FileAsset]]:
    entity = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.canonical_name) == ENTITY_NAME)
        .where(col(Entity.archived_at).is_(None))
    ).first()
    if entity is None:
        raise SystemExit(
            f"{ENTITY_NAME!r} is missing; run backend.scripts.seeds.seed_geo_alert_demo first"
        )
    actor_id = project.owner_id
    _retire_legacy_media(session, project, entity)
    files: list[FileAsset] = []
    for filename, name, title, detail, accent, role, collection_id, captured_at in MEDIA_FILES:
        file_asset = _existing_file(session, project.id, filename)
        if file_asset is None:
            file_asset = create_file_asset(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                created_by=actor_id,
                data=_png(
                    "Seed Truck yard camera 04",
                    "Aligned inspection frame",
                    accent,
                    role,
                ),
                filename=filename,
                content_type="image/png",
                name=name,
                metadata={
                    "source": "operational_map_seed",
                    "entity_id": str(entity.id),
                    "operational_media": {
                        "caption": detail,
                        "captured_at": captured_at,
                        "source_label": "Seed yard camera 04",
                        "source_class": "simulated",
                        "role": role,
                        "collection_id": collection_id,
                        "latitude": SITE_LATITUDE,
                        "longitude": SITE_LONGITUDE,
                        "footprint": SITE_FOOTPRINT,
                    },
                },
            )
        else:
            metadata = dict(file_asset.extra_metadata or {})
            metadata["operational_media"] = {
                "caption": detail,
                "captured_at": captured_at,
                "source_label": "Seed yard camera 04",
                "source_class": "simulated",
                "role": role,
                "collection_id": collection_id,
                "latitude": SITE_LATITUDE,
                "longitude": SITE_LONGITUDE,
                "footprint": SITE_FOOTPRINT,
            }
            file_asset.extra_metadata = metadata
            session.add(file_asset)
        files.append(file_asset)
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
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=actor_id,
            ),
            tenant_id=project.tenant_id,
            expected_project_id=project.id,
        )
    video = _ensure_video_file(session, project, entity)
    files.append(video)
    operation = _ensure_comparison_operation(session, project, files)
    _ensure_comparison_run(session, project, entity, operation)
    return entity, files


def _ensure_video_file(session: Session, project: Project, entity: Entity) -> FileAsset:
    filename = "seed-truck-yard-camera.mp4"
    file_asset = _existing_file(session, project.id, filename)
    metadata = {
        "source": "operational_map_seed",
        "entity_id": str(entity.id),
        "operational_media": {
            "caption": "Response vehicle clears the west approach",
            "captured_at": "2026-08-11T21:09:30-05:00",
            "source_label": "Seed yard camera 04",
            "source_class": "simulated",
            "role": "single",
            "latitude": SITE_LATITUDE,
            "longitude": SITE_LONGITUDE,
        },
    }
    if file_asset is None:
        file_asset = create_file_asset(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=project.owner_id,
            data=operational_video_bytes(),
            filename=filename,
            content_type="video/mp4",
            name="Seed Truck yard camera clip",
            metadata=metadata,
        )
    else:
        file_asset.extra_metadata = metadata
        session.add(file_asset)
    record_citations(
        session,
        target_kind=AssetKind.ENTITY,
        target_id=entity.id,
        target_locator={"property": "media"},
        sources=[
            CitationSource(
                kind=AssetKind.FILE, id=file_asset.id, edge_type=CITATION_EDGE_TYPE_EVIDENCE_FOR
            )
        ],
        emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_USER_DIRECT, user_id=project.owner_id),
        tenant_id=project.tenant_id,
        expected_project_id=project.id,
    )
    return file_asset


def _retire_legacy_media(session: Session, project: Project, entity: Entity) -> None:
    legacy_names = (
        "seed-truck-site-overview.svg",
        "seed-truck-inspection.svg",
        "seed-truck-site-overview.png",
        "seed-truck-inspection.png",
    )
    legacy = session.exec(
        select(FileAsset)
        .where(col(FileAsset.project_id) == project.id)
        .where(col(FileAsset.filename).in_(legacy_names))
        .where(col(FileAsset.deleted_at).is_(None))
    ).all()
    if not legacy:
        return
    legacy_ids = {row.id for row in legacy}
    edges = session.exec(
        select(AssetEdge)
        .where(col(AssetEdge.upstream_kind) == AssetKind.FILE.value)
        .where(col(AssetEdge.upstream_id).in_(legacy_ids))
        .where(col(AssetEdge.downstream_kind) == AssetKind.ENTITY.value)
        .where(col(AssetEdge.downstream_id) == entity.id)
        .where(col(AssetEdge.edge_type) == CITATION_EDGE_TYPE_EVIDENCE_FOR)
    ).all()
    for edge in edges:
        session.delete(edge)
    removed_at = utcnow()
    for file_asset in legacy:
        file_asset.deleted_at = removed_at
        session.add(file_asset)


def _ensure_comparison_operation(
    session: Session, project: Project, files: list[FileAsset]
) -> OntologyOperationTypeDefinition:
    operation = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(col(OntologyOperationTypeDefinition.project_id) == project.id)
        .where(col(OntologyOperationTypeDefinition.name) == "compare_site_imagery")
    ).first()
    image_files = [file for file in files if file.content_type.startswith("image/")]
    config = {
        "before_file_id": str(image_files[0].id),
        "after_file_id": str(image_files[1].id),
    }
    if operation is not None:
        operation.execution_adapter = "media_comparison"
        operation.adapter_config = config
        operation.description = (
            "Compare governed before and after captures for visible site change."
        )
        session.add(operation)
        return operation
    return create_operation_type(
        session,
        project=project,
        name="compare_site_imagery",
        display_name="Compare site imagery",
        target_entity_type="facility",
        description="Compare governed before and after captures for visible site change.",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="media_comparison",
        adapter_config=config,
        actor_id=project.owner_id,
    )


def _ensure_comparison_run(
    session: Session,
    project: Project,
    entity: Entity,
    operation: OntologyOperationTypeDefinition,
) -> None:
    existing = session.exec(
        select(OntologyOperationRun)
        .where(col(OntologyOperationRun.operation_type_id) == operation.id)
        .where(col(OntologyOperationRun.target_entity_id) == entity.id)
        .where(col(OntologyOperationRun.status).in_(("approved", "executing", "succeeded")))
    ).first()
    expected_ids = {
        "before_file_id": str((operation.adapter_config or {}).get("before_file_id", "")),
        "after_file_id": str((operation.adapter_config or {}).get("after_file_id", "")),
    }
    existing_result = (existing.result or {}) if existing is not None else {}
    comparison = existing_result.get("media_comparison") or existing_result
    if existing is not None and all(
        str(comparison.get(key, "")) == value for key, value in expected_ids.items()
    ):
        return
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=entity,
        actor_id=project.owner_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        rationale="Seeded before/after site inspection comparison",
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=project.owner_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    args = parser.parse_args()
    register_models()
    engine = create_ontology_cli_engine()
    project_id = uuid.UUID(args.project_id)
    with Session(engine) as session:
        project = session.get(Project, project_id)
        if project is None:
            raise SystemExit(f"project {project_id} not found")
        entity, files = seed_operational_profile(session, project)
        session.commit()
        print(f"attached {len(files)} media files to {entity.canonical_name} ({entity.id})")


if __name__ == "__main__":
    main()
