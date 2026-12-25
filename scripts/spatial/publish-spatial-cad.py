#!/usr/bin/env python3
"""Publish agent-authored CAD as governed ontology entities and one revision."""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from lodge_sdk import LodgeClient

TYPE_PROPERTIES = [
    {"name": "length_m", "display_name": "Length", "type": "number"},
    {"name": "width_m", "display_name": "Width", "type": "number"},
    {"name": "height_m", "display_name": "Height", "type": "number"},
    {"name": "confidence", "display_name": "Confidence", "type": "number"},
    {"name": "assumptions", "display_name": "Assumptions", "type": "string"},
    {"name": "source_evidence", "display_name": "Source evidence", "type": "string"},
]


def _type_description(name: str) -> str:
    return f"A persistent physical {name.replace('_', ' ')} reconstructed from spatial evidence."


def _manifest_path(root: Path, relative_path: object) -> Path:
    candidate = (root / str(relative_path)).resolve()
    resolved_root = root.resolve()
    if not candidate.is_relative_to(resolved_root):
        raise ValueError("CAD geometry path escapes the manifest directory")
    if not candidate.is_file():
        raise ValueError(f"CAD geometry file does not exist: {relative_path}")
    return candidate


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required")
    return value


def _all_entities(client: LodgeClient, project_id: str) -> list[dict[str, Any]]:
    entities: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = client.list_ontology_entities(project_id, limit=201, offset=offset)
        if not isinstance(page, list):
            raise ValueError("ontology entity listing returned an invalid response")
        entities.extend(page)
        if len(page) < 201:
            return entities
        offset += len(page)


def _ensure_types(
    client: LodgeClient,
    project_id: str,
    required_types: set[str],
) -> None:
    rows = client.get("/admin/entity-types", params={"project_id": project_id})
    existing = {
        str(row["name"]) for row in rows if isinstance(row, dict) and row.get("name") is not None
    }
    for name in sorted(required_types - existing):
        client.create_ontology_type(
            project_id,
            name=name,
            display_name=name.replace("_", " ").title(),
            description=_type_description(name),
        )


def _entity_ids(
    client: LodgeClient,
    project_id: str,
    manifest_entities: list[dict[str, Any]],
) -> dict[tuple[str, str], str]:
    existing = _all_entities(client, project_id)
    identifiers = {
        (str(row.get("entity_type")), str(row.get("canonical_name"))): str(row["id"])
        for row in existing
        if row.get("id") and row.get("entity_type") and row.get("canonical_name")
    }
    for entity in manifest_entities:
        key = (str(entity["entity_type"]), str(entity["name"]))
        if key in identifiers:
            continue
        created = client.create_ontology_entity(
            project_id,
            entity_type=key[0],
            canonical_name=key[1],
            context_summary=(
                "Physical entity reconstructed from measured source-scan evidence. "
                "Render geometry is revisioned separately from ontology properties."
            ),
        )
        identifiers[key] = str(created["id"])
    return identifiers


def publish(cad_dir: Path, receipt_path: Path) -> dict[str, Any]:
    manifest = json.loads((cad_dir / "cad-manifest.json").read_text())
    entities = manifest.get("entities")
    if not isinstance(entities, list) or not entities:
        raise ValueError("CAD manifest contains no entities")
    if os.environ.get("LODGE_CAPABILITY_SOCKET"):
        return _publish_with_capability_sdk(cad_dir, receipt_path, manifest, entities)

    from lodge_sdk import LodgeClient

    project_id = _required_env("LODGE_PROJECT_ID")
    model_id = _required_env("LODGE_SITE_MODEL_ID")
    with LodgeClient(
        base_url=_required_env("LODGE_BASE_URL"),
        api_key=_required_env("LODGE_API_KEY"),
        tenant_id=os.environ.get("LODGE_TENANT_ID") or None,
        project_branch_id=_required_env("LODGE_BRANCH_ID"),
        timeout_seconds=120.0,
    ) as client:
        _ensure_types(
            client,
            project_id,
            {str(entity["entity_type"]) for entity in entities},
        )
        identifiers = _entity_ids(client, project_id, entities)
        revision_entities: list[dict[str, Any]] = []
        uploads: list[dict[str, str]] = []
        for entity in entities:
            geometry_path = _manifest_path(cad_dir, entity["geometry_path"])
            uploaded = client.upload_project_file(
                project_id, geometry_path, content_type="model/gltf-binary"
            )
            key = (str(entity["entity_type"]), str(entity["name"]))
            uploads.append(
                {
                    "entity_id": identifiers[key],
                    "geometry_file_id": str(uploaded["id"]),
                    "geometry_path": str(entity["geometry_path"]),
                }
            )
            revision_entities.append(
                {
                    "entity_id": identifiers[key],
                    "name": entity["name"],
                    "position_m": entity["position_m"],
                    "orientation_degrees": entity["orientation_degrees"],
                    "geometry_file_id": str(uploaded["id"]),
                    "confidence": entity["confidence"],
                    "evidence": json.dumps(entity["evidence"], sort_keys=True),
                }
            )
        revision = client.create_spatial_reconstruction(
            model_id,
            revision_name=str(manifest["name"]),
            entities=revision_entities,
        )
    receipt = {
        "project_id": project_id,
        "branch_id": _required_env("LODGE_BRANCH_ID"),
        "source_model_id": model_id,
        "revision": revision,
        "uploads": uploads,
    }
    receipt_path.write_text(json.dumps(receipt, indent=2))
    return receipt


def _call_capability(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    from lodge_agent import call

    result = call(name, arguments)
    if not isinstance(result, dict):
        raise RuntimeError(f"{name} returned an invalid response")
    if result.get("error") or result.get("ok") is False:
        raise RuntimeError(f"{name} failed: {result.get('error') or result}")
    return result


def _capability_workspace_id(manifest: dict[str, Any]) -> str:
    requested = str(manifest.get("ontology_workspace_id") or "").strip()
    listed = _call_capability(
        "query_ontology_workspace",
        {"action": "list_workspaces", "include_archived": False, "limit": 200},
    )
    rows = [row for row in listed.get("rows", []) if isinstance(row, dict)]
    if requested:
        if any(str(row.get("id")) == requested for row in rows):
            return requested
        raise RuntimeError("CAD manifest ontology_workspace_id is not available")
    if len(rows) != 1 or not rows[0].get("id"):
        raise RuntimeError(
            "CAD publication requires ontology_workspace_id when the branch does not have "
            "exactly one ontology workspace"
        )
    return str(rows[0]["id"])


def _ensure_capability_types(entities: list[dict[str, Any]], workspace_id: str) -> None:
    listed = _call_capability(
        "query_ontology_workspace",
        {"action": "list_entity_types", "include_deprecated": False, "limit": 200},
    )
    rows = (
        listed.get("rows")
        or listed.get("entity_types")
        or listed.get("items")
        or listed.get("types")
        or []
    )
    existing = {
        str(row.get("name"))
        for row in rows
        if isinstance(row, dict) and row.get("name") is not None
    }
    for name in sorted({str(item["entity_type"]) for item in entities} - existing):
        _call_capability(
            "control_ontology_workspace",
            {
                "action": "create_entity_type",
                "workspace_id": workspace_id,
                "name": name,
                "display_name": name.replace("_", " ").title(),
                "description": _type_description(name),
                "stratum": "world",
                "properties": TYPE_PROPERTIES,
            },
        )


def _publish_with_capability_sdk(
    cad_dir: Path,
    receipt_path: Path,
    manifest: dict[str, Any],
    entities: list[dict[str, Any]],
) -> dict[str, Any]:
    workspace_id = _capability_workspace_id(manifest)
    _ensure_capability_types(entities, workspace_id)
    materialized = _call_capability(
        "materialize_ontology_records",
        {
            "entities": [
                {
                    "type": entity["entity_type"],
                    "name": entity["name"],
                    "properties": {
                        "length_m": entity["size_m"][0],
                        "width_m": entity["size_m"][1],
                        "height_m": entity["size_m"][2],
                        "confidence": entity["confidence"],
                        "assumptions": "Parametric CAD fitted to observed scan evidence.",
                        "source_evidence": json.dumps(entity["evidence"], sort_keys=True),
                    },
                }
                for entity in entities
            ]
        },
    )
    identifiers = {
        (str(row["type"]), str(row["name"])): str(row["entity_id"])
        for row in materialized.get("entities", [])
    }
    if len(identifiers) != len(entities):
        raise RuntimeError("materialize_ontology_records did not resolve every CAD entity")

    uploads: list[dict[str, str]] = []
    revision_entities: list[dict[str, Any]] = []
    for entity in entities:
        geometry_path = _manifest_path(cad_dir, entity["geometry_path"])
        artifact = _call_capability(
            "materialize_artifact",
            {
                "filename": geometry_path.name,
                "content_type": "model/gltf-binary",
                "content_base64": base64.b64encode(geometry_path.read_bytes()).decode("ascii"),
                "display_name": f"{entity['name']} geometry",
                "summary": "Entity-local parametric CAD geometry fitted to source-scan evidence.",
                "role": "spatial_entity_geometry",
            },
        )
        geometry_file_id = str(artifact["asset"]["asset_id"])
        entity_id = identifiers[(str(entity["entity_type"]), str(entity["name"]))]
        uploads.append(
            {
                "entity_id": entity_id,
                "geometry_file_id": geometry_file_id,
                "geometry_path": geometry_path.name,
            }
        )
        revision_entities.append(
            {
                "entity_id": entity_id,
                "name": entity["name"],
                "position_m": entity["position_m"],
                "orientation_degrees": entity["orientation_degrees"],
                "geometry_file_id": geometry_file_id,
                "confidence": entity["confidence"],
                "evidence": json.dumps(entity["evidence"], sort_keys=True),
            }
        )

    revision = _call_capability(
        "refine_spatial_reconstruction",
        {
            "site_model_id": str(manifest["source_model_id"]),
            "revision_name": str(manifest["name"]),
            "entities": revision_entities,
        },
    )
    receipt = {
        "source_model_id": str(manifest["source_model_id"]),
        "revision": revision,
        "uploads": uploads,
    }
    receipt_path.write_text(json.dumps(receipt, indent=2))
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cad_dir", type=Path)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    receipt_path = args.receipt or args.cad_dir / "publish-receipt.json"
    try:
        receipt = publish(args.cad_dir, receipt_path)
    except Exception as exc:
        if exc.__class__.__name__ == "ApiError" and hasattr(exc, "body"):
            raise SystemExit(f"Lodge API rejected CAD publication: {exc.body}") from exc
        raise
    print(json.dumps(receipt["revision"], indent=2))


if __name__ == "__main__":
    main()
