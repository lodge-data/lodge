"""Assemble a simulator-neutral scene from a verified Lodge world snapshot."""

from __future__ import annotations

from typing import Any

try:
    from .world_scene_validation import (
        asset_path,
        is_sha256,
        positive_vector,
        quaternion,
        uuid_string,
        vector,
    )
except ImportError:
    from world_scene_validation import (
        asset_path,
        is_sha256,
        positive_vector,
        quaternion,
        uuid_string,
        vector,
    )

SCENE_SCHEMA = "lodge.external-world-scene.v1"
SUPPORTED_SNAPSHOT_SCHEMA_VERSIONS = frozenset({2, 3, 4, 5, 6, 7, 8, 9})


def assemble_scene(
    request: dict[str, Any],
    *,
    snapshot: dict[str, Any],
    manifest: dict[str, Any],
    materialized: dict[str, str],
    snapshot_id: str,
    snapshot_hash: str,
    site_model_id: str,
) -> dict[str, Any]:
    raw_entities = snapshot.get("entities")
    raw_relationships = snapshot.get("relationships")
    if (
        snapshot.get("schema_version") not in SUPPORTED_SNAPSHOT_SCHEMA_VERSIONS
        or not isinstance(raw_entities, list)
    ):
        raise ValueError("world snapshot schema is unsupported")
    if not isinstance(raw_relationships, list):
        raise ValueError("world snapshot relationships are malformed")
    geometry_paths = _geometry_paths(manifest)
    entities: list[dict[str, Any]] = []
    entity_ids: set[str] = set()
    root_ids: set[str] = set()
    for raw_entity in raw_entities:
        entity = _scene_entity(
            raw_entity,
            geometry_paths=geometry_paths,
            materialized=materialized,
        )
        if entity["id"] in entity_ids:
            raise ValueError("world snapshot contains duplicate entity identities")
        entity_ids.add(entity["id"])
        if entity["frame"]["root"]:
            root_ids.add(entity["id"])
        entities.append(entity)
    expected_geometries = {
        (entity["id"], entity["geometry"]["binding_id"])
        for entity in entities
        if isinstance(entity.get("geometry"), dict) and entity["geometry"].get("kind") == "glb"
    }
    if set(geometry_paths) != expected_geometries:
        raise ValueError("world asset geometry mappings do not match the frozen snapshot")
    site_model = snapshot["site_model"]
    facility_id = uuid_string(site_model.get("facility_entity_id"), label="facility entity id")
    root_request = request.get("root_frame")
    root_id = uuid_string(
        root_request.get("entity_id") if isinstance(root_request, dict) else None,
        label="task root frame entity id",
    )
    if root_id != facility_id or root_ids != {facility_id}:
        raise ValueError("task root frame does not match the snapshot facility frame")
    _validate_frame_tree(entities, root_id=root_id)
    root_geometry = next(entity["geometry"] for entity in entities if entity["id"] == root_id)
    if (
        any(
            (entity["geometry"] or {}).get("kind") == "site_model"
            for entity in entities
            if entity["id"] != root_id
        )
        or (root_geometry or {}).get("kind") != "site_model"
    ):
        raise ValueError("site-model geometry must belong only to the facility root")
    roles = _role_entity_ids(request, entity_ids=entity_ids)
    relationships = [_scene_relationship(item, entity_ids=entity_ids) for item in raw_relationships]
    if len({relationship["id"] for relationship in relationships}) != len(relationships):
        raise ValueError("world snapshot contains duplicate relationship identities")
    manifest_site = manifest["site_model"]
    return {
        "schema": SCENE_SCHEMA,
        "world_snapshot": {"id": snapshot_id, "sha256": snapshot_hash},
        "site_model": {
            "id": site_model_id,
            "facility_entity_id": facility_id,
            "name": site_model.get("name"),
            "version": site_model.get("version"),
            "source_format": manifest_site["source_format"],
            "source_path": materialized[asset_path(manifest_site["path"])],
            "source_sha256": manifest_site["sha256"],
        },
        "root_frame_entity_id": root_id,
        "roles": roles,
        "entities": entities,
        "relationships": relationships,
    }


def role_entity(scene: dict[str, Any], role: str) -> dict[str, Any]:
    role_ids = scene.get("roles", {}).get(role)
    if not isinstance(role_ids, list) or len(role_ids) != 1:
        raise ValueError(f"external task requires exactly one {role!r} role entity")
    entities = {entity["id"]: entity for entity in scene.get("entities", [])}
    try:
        return entities[role_ids[0]]
    except KeyError as exc:
        raise ValueError(f"external task role {role!r} has no scene entity") from exc


def _scene_entity(
    raw: object,
    *,
    geometry_paths: dict[tuple[str, str], dict[str, str]],
    materialized: dict[str, str],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("world snapshot entity is malformed")
    entity_id = uuid_string(raw.get("id"), label="entity id")
    entity_type = raw.get("entity_type")
    canonical_name = raw.get("canonical_name")
    if not isinstance(entity_type, str) or not entity_type:
        raise ValueError("world snapshot entity type is invalid")
    if not isinstance(canonical_name, str) or not canonical_name:
        raise ValueError("world snapshot entity name is invalid")
    frame = raw.get("frame")
    if not isinstance(frame, dict):
        raise ValueError("world snapshot entity has no spatial frame")
    root = frame.get("root")
    if not isinstance(root, bool):
        raise ValueError("world snapshot entity frame has no root marker")
    geometry = _scene_geometry(
        entity_id,
        raw.get("geometry"),
        geometry_paths=geometry_paths,
        materialized=materialized,
    )
    return {
        "id": entity_id,
        "entity_type": entity_type,
        "canonical_name": canonical_name,
        "aliases": raw.get("aliases"),
        "properties": raw.get("properties"),
        "state": raw.get("state"),
        "confidence": raw.get("confidence"),
        "review_status": raw.get("review_status"),
        "geometry": geometry,
        "frame": {
            "root": root,
            "position_m": vector(frame.get("position_m"), length=3, label="entity position"),
            "orientation_quaternion_xyzw": quaternion(frame.get("orientation_quaternion")),
            "parent_entity_id": (
                uuid_string(frame.get("parent_entity_id"), label="parent frame entity id")
                if not root
                else None
            ),
        },
    }


def _scene_geometry(
    entity_id: str,
    raw: object,
    *,
    geometry_paths: dict[tuple[str, str], dict[str, str]],
    materialized: dict[str, str],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("world snapshot entity geometry is malformed")
    kind = raw.get("kind")
    if kind == "site_model":
        return {"kind": kind}
    binding_id = uuid_string(raw.get("binding_id"), label="geometry binding id")
    if kind == "box":
        return {
            "kind": kind,
            "binding_id": binding_id,
            "dimensions_m": positive_vector(raw.get("dimensions_m"), label="box dimensions"),
        }
    if kind == "glb":
        digest = raw.get("source_content_hash")
        if not is_sha256(digest):
            raise ValueError("GLB geometry has an invalid content hash")
        try:
            mapping = geometry_paths[(entity_id, binding_id)]
        except KeyError as exc:
            raise ValueError("GLB geometry is missing from the world asset manifest") from exc
        if mapping["sha256"] != digest:
            raise ValueError("GLB geometry hash does not match the frozen snapshot")
        return {
            "kind": kind,
            "binding_id": binding_id,
            "path": mapping["path"],
            "source_path": materialized[mapping["path"]],
            "sha256": digest,
            "visual_node_paths": _visual_node_paths(raw.get("visual_node_paths")),
        }
    raise ValueError("world snapshot entity geometry kind is unsupported")


def _visual_node_paths(raw: object) -> list[list[str]]:
    if not isinstance(raw, list):
        raise ValueError("GLB geometry has no visual-node manifest")
    paths: list[list[str]] = []
    keys: set[tuple[str, ...]] = set()
    for value in raw:
        if (
            not isinstance(value, list)
            or not value
            or len(value) > 32
            or any(
                not isinstance(segment, str)
                or not segment
                or len(segment) > 128
                or segment in {".", ".."}
                or "/" in segment
                for segment in value
            )
        ):
            raise ValueError("GLB geometry visual-node path is malformed")
        key = tuple(value)
        if key in keys:
            raise ValueError("GLB geometry visual-node paths are not unique")
        keys.add(key)
        paths.append(list(value))
    return paths


def _geometry_paths(manifest: dict[str, Any]) -> dict[tuple[str, str], dict[str, str]]:
    mappings: dict[tuple[str, str], dict[str, str]] = {}
    for item in manifest["entity_geometries"]:
        if not isinstance(item, dict):
            raise ValueError("world asset geometry mapping is malformed")
        key = (
            uuid_string(item.get("entity_id"), label="geometry entity id"),
            uuid_string(item.get("binding_id"), label="geometry binding id"),
        )
        if key in mappings:
            raise ValueError("world asset manifest duplicates a geometry binding")
        digest = item.get("sha256")
        if not is_sha256(digest):
            raise ValueError("world asset geometry mapping has an invalid hash")
        mappings[key] = {"path": asset_path(item.get("path")), "sha256": digest}
    return mappings


def _role_entity_ids(request: dict[str, Any], *, entity_ids: set[str]) -> dict[str, list[str]]:
    roles = request.get("roles")
    if not isinstance(roles, dict) or not roles:
        raise ValueError("external task has no entity roles")
    resolved: dict[str, list[str]] = {}
    for role, members in roles.items():
        if not isinstance(role, str) or not role or not isinstance(members, list) or not members:
            raise ValueError("external task role is malformed")
        ids = [
            uuid_string(
                member.get("entity_id") if isinstance(member, dict) else None,
                label="role entity id",
            )
            for member in members
        ]
        if len(ids) != len(set(ids)) or not set(ids) <= entity_ids:
            raise ValueError("external task role references entities outside the frozen snapshot")
        resolved[role] = ids
    return resolved


def _validate_frame_tree(entities: list[dict[str, Any]], *, root_id: str) -> None:
    parents = {
        entity["id"]: entity["frame"]["parent_entity_id"]
        for entity in entities
        if not entity["frame"]["root"]
    }
    known_ids = set(parents) | {root_id}
    if any(parent not in known_ids for parent in parents.values()):
        raise ValueError("world snapshot entity frame references an unknown parent")
    for entity_id in parents:
        current = entity_id
        visited: set[str] = set()
        while current != root_id:
            if current in visited or current not in parents:
                raise ValueError("world snapshot entity frames do not form a rooted tree")
            visited.add(current)
            current = parents[current]


def _scene_relationship(raw: object, *, entity_ids: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("world snapshot relationship is malformed")
    relationship_id = uuid_string(raw.get("id"), label="relationship id")
    from_id = uuid_string(raw.get("from_entity_id"), label="relationship source id")
    to_id = uuid_string(raw.get("to_entity_id"), label="relationship target id")
    if from_id not in entity_ids or to_id not in entity_ids:
        raise ValueError("world snapshot relationship escapes the scene")
    return {
        "id": relationship_id,
        "from_entity_id": from_id,
        "to_entity_id": to_id,
        "relationship_type": raw.get("relationship_type"),
        "properties": raw.get("properties"),
        "valid_from": raw.get("valid_from"),
        "valid_to": raw.get("valid_to"),
    }


__all__ = ["assemble_scene", "role_entity"]
