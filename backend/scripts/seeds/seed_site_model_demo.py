"""Seed rollback-capable 3D site-model versions on a mapped ontology entity."""

from __future__ import annotations

import argparse
import io
import json
import math
import struct
import uuid
import zipfile
from datetime import datetime, timezone

from sqlmodel import Session, col, select

import backend.modules.ontology  # noqa: F401
from backend.core.files.persistence import create_file_asset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.modules.ontology.geo.site_models import execute_site_model_validation
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine

DEMO_ENTITY_NAME = "Seed Truck (placed)"
DEMO_MODEL_NAME = "Golden operations site"
DEMO_LONGITUDE = -105.2211
DEMO_LATITUDE = 39.7555
DEMO_ALTITUDE_METRES = 1_735.0


def _glb(*, boxes: list[tuple[float, float, float, float, float, float]]) -> bytes:
    """Build one mesh from axis-aligned boxes: centre x/y, base z, width/depth/height."""
    positions: list[tuple[float, float, float]] = []
    indices: list[int] = []
    box_indices = [
        0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7,
        0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5,
        2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7,
    ]
    for center_x, center_y, base_z, width, depth, height in boxes:
        x, y = width / 2, depth / 2
        base = len(positions)
        positions.extend(
            [
                (center_x - x, center_y - y, base_z),
                (center_x + x, center_y - y, base_z),
                (center_x + x, center_y + y, base_z),
                (center_x - x, center_y + y, base_z),
                (center_x - x, center_y - y, base_z + height),
                (center_x + x, center_y - y, base_z + height),
                (center_x + x, center_y + y, base_z + height),
                (center_x - x, center_y + y, base_z + height),
            ]
        )
        indices.extend(base + index for index in box_indices)

    minimum = [min(position[axis] for position in positions) for axis in range(3)]
    maximum = [max(position[axis] for position in positions) for axis in range(3)]
    position_bytes = b"".join(struct.pack("<3f", *position) for position in positions)
    index_bytes = b"".join(struct.pack("<H", index) for index in indices)
    binary = position_bytes + index_bytes
    binary += b"\0" * ((4 - len(binary) % 4) % 4)
    document = {
        "asset": {"version": "2.0", "generator": "Lodge site-model demo"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(position_bytes), "target": 34962},
            {
                "buffer": 0,
                "byteOffset": len(position_bytes),
                "byteLength": len(index_bytes),
                "target": 34963,
            },
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(positions),
                "type": "VEC3",
                "min": minimum,
                "max": maximum,
            },
            {"bufferView": 1, "componentType": 5123, "count": len(indices), "type": "SCALAR"},
        ],
    }
    json_bytes = json.dumps(document, separators=(",", ":")).encode()
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(binary)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<I4s", len(json_bytes), b"JSON")
        + json_bytes
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def _ecef_transform(longitude: float, latitude: float, altitude: float) -> list[float]:
    lon, lat = math.radians(longitude), math.radians(latitude)
    semi_major, eccentricity_squared = 6_378_137.0, 6.69437999014e-3
    radius = semi_major / math.sqrt(1 - eccentricity_squared * math.sin(lat) ** 2)
    x = (radius + altitude) * math.cos(lat) * math.cos(lon)
    y = (radius + altitude) * math.cos(lat) * math.sin(lon)
    z = (radius * (1 - eccentricity_squared) + altitude) * math.sin(lat)
    return [
        -math.sin(lon),
        math.cos(lon),
        0,
        0,
        -math.sin(lat) * math.cos(lon),
        -math.sin(lat) * math.sin(lon),
        math.cos(lat),
        0,
        math.cos(lat) * math.cos(lon),
        math.cos(lat) * math.sin(lon),
        math.sin(lat),
        0,
        x,
        y,
        z,
        1,
    ]


def _source_archive(*, version: int) -> bytes:
    if version == 1:
        boxes = [(0.0, 0.0, 0.0, 70.0, 45.0, 18.0)]
        width, depth, height = 70.0, 45.0, 18.0
    elif version == 2:
        boxes = [(0.0, 0.0, 0.0, 85.0, 55.0, 26.0)]
        width, depth, height = 85.0, 55.0, 26.0
    else:
        # A legible inspection model, not a featureless proxy cube: two wings,
        # a rear connector, a lower entrance block, rooftop plant, and a plinth.
        boxes = [
            (0.0, 0.0, 0.0, 108.0, 82.0, 1.5),
            (-34.0, 0.0, 1.5, 24.0, 68.0, 24.0),
            (34.0, 0.0, 1.5, 24.0, 68.0, 30.0),
            (0.0, 26.0, 1.5, 44.0, 16.0, 24.0),
            (0.0, -26.0, 1.5, 26.0, 16.0, 10.0),
            (-34.0, 5.0, 25.5, 10.0, 18.0, 5.0),
            (34.0, 7.0, 31.5, 12.0, 20.0, 5.0),
        ]
        width, depth, height = 108.0, 82.0, 36.5
    tileset = {
        "asset": {"version": "1.1", "copyright": "Lodge seeded customer model"},
        "geometricError": 100,
        "root": {
            "transform": _ecef_transform(
                DEMO_LONGITUDE,
                DEMO_LATITUDE,
                DEMO_ALTITUDE_METRES,
            ),
            "boundingVolume": {
                "box": [0, 0, height / 2, width / 2, 0, 0, 0, depth / 2, 0, 0, 0, height / 2]
            },
            "geometricError": 0,
            "refine": "ADD",
            "content": {"uri": "model.glb"},
        },
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("tileset.json", json.dumps(tileset))
        archive.writestr("model.glb", _glb(boxes=boxes))
    return output.getvalue()


def _entity(session: Session, project_id: uuid.UUID) -> Entity:
    entity = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.canonical_name) == DEMO_ENTITY_NAME)
        .where(col(Entity.archived_at).is_(None))
    ).first()
    if entity is None:
        raise SystemExit(f"{DEMO_ENTITY_NAME!r} is missing; run seed_geo_alert_demo first")
    return entity


def seed(session: Session, project: Project) -> list[SiteModelVersion]:
    entity = _entity(session, project.id)
    versions: list[SiteModelVersion] = []
    for version in (1, 2, 3, 4):
        model = session.exec(
            select(SiteModelVersion)
            .where(col(SiteModelVersion.project_id) == project.id)
            .where(col(SiteModelVersion.facility_entity_id) == entity.id)
            .where(col(SiteModelVersion.name) == DEMO_MODEL_NAME)
            .where(col(SiteModelVersion.version) == version)
        ).first()
        if model is None:
            payload = _source_archive(version=version)
            source = create_file_asset(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                created_by=project.owner_id,
                data=payload,
                filename=f"golden-site-v{version}.zip",
                content_type="application/zip",
                name=f"{DEMO_MODEL_NAME} v{version}",
                metadata={"source": "site_model_demo", "facility_entity_id": str(entity.id)},
            )
            model = SiteModelVersion(
                tenant_id=project.tenant_id,
                project_id=project.id,
                facility_entity_id=entity.id,
                source_file_id=source.id,
                created_by=project.owner_id,
                name=DEMO_MODEL_NAME,
                version=version,
                progress={"stage": "queued", "completed": 0, "total": 0},
            )
            session.add(model)
            session.commit()
            execute_site_model_validation(session, model_id=model.id)
            session.commit()
            session.refresh(model)
        versions.append(model)
    if any(model.status != "ready" for model in versions):
        failures = ", ".join(
            f"v{model.version}: {model.error or model.status}" for model in versions
        )
        raise SystemExit(f"site-model demo validation failed: {failures}")
    for index, model in enumerate(versions):
        model = ensure_working_copy(
            session, model, resource_kind="site_model", display_name=model.name
        )
        versions[index] = model
        model.activated_at = datetime.now(timezone.utc) if model.version == 4 else None
        session.add(model)
    session.commit()
    return versions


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
        versions = seed(session, project)
        print(f"seeded {len(versions)} site-model versions; v4 is active")


if __name__ == "__main__":
    main()
