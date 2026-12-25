"""Project a governed external-task artifact into an immutable spatial revision."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any

from sqlmodel import Session

from backend.core.spatial.reconstruction import create_reconstruction_revision
from backend.core.spatial.visual_node_bindings import parse_visual_node_bindings
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SiteModelVersion
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.operations.errors import OperationValidationError

RECONSTRUCTION_SCHEMA = "lodge.spatial-reconstruction.v1"
MAX_RECONSTRUCTION_PROPOSAL_BYTES = 1024 * 1024
_ARTIFACT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_REQUIRED_TOP_LEVEL_KEYS = frozenset({"schema", "revision_name", "entities"})
_OPTIONAL_TOP_LEVEL_KEYS = frozenset({"observed_at"})
_ENTITY_BASE_KEYS = frozenset(
    {
        "entity_id",
        "name",
        "position_m",
        "orientation_degrees",
        "confidence",
        "evidence",
    }
)
_ENTITY_OPTIONAL_KEYS = frozenset({"render_mode", "visual_node_bindings"})


def parse_reconstruction_projection_config(config: dict[str, Any]) -> dict[str, str] | None:
    raw = config.get("result_projection")
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"kind", "artifact"}:
        raise OperationValidationError("external_task result_projection has an invalid shape")
    if raw.get("kind") != "spatial_reconstruction":
        raise OperationValidationError("external_task result_projection kind is unsupported")
    artifact = raw.get("artifact")
    if not isinstance(artifact, str) or not _ARTIFACT_NAME.fullmatch(artifact):
        raise OperationValidationError(
            "external_task result_projection requires a valid artifact name"
        )
    return {"kind": "spatial_reconstruction", "artifact": artifact}


def project_external_reconstruction(
    session: Session,
    *,
    run: OntologyOperationRun,
    source_model: SiteModelVersion,
    root: Entity,
    role_entities: tuple[Entity, ...],
    output_files: dict[str, FileAsset],
    config: dict[str, Any],
    external_task_id: str,
) -> dict[str, Any] | None:
    projection = parse_reconstruction_projection_config(config)
    if projection is None:
        return None
    proposal_file = output_files.get(projection["artifact"])
    if proposal_file is None:
        raise OperationValidationError(
            "external task omitted the configured reconstruction artifact"
        )
    if proposal_file.content_type.split(";", 1)[0].strip().lower() != "application/json":
        raise OperationValidationError("reconstruction artifact must be application/json")
    proposal = _load_proposal(proposal_file)
    specs = _resolve_specs(
        proposal,
        allowed_entity_ids={root.id, *(entity.id for entity in role_entities)},
        output_files=output_files,
    )
    actor_id = run.approved_by or run.executed_by or run.proposed_by
    try:
        revision = create_reconstruction_revision(
            session,
            project_id=run.project_id,
            source=source_model,
            revision_name=proposal["revision_name"],
            specs=specs,
            actor_id=actor_id,
            trigger_kind="ontology_operation",
            projector_id="resource_task:external_reconstruction",
            observed_at=proposal.get("observed_at"),
            projection_source_file_id=proposal_file.id,
            projection_metadata={
                "source_operation_run_id": str(run.id),
                "external_task_id": external_task_id,
                "proposal_file_id": str(proposal_file.id),
            },
            commit=False,
        )
    except ValueError as exc:
        raise OperationValidationError(str(exc)) from exc
    return {
        "site_model_id": str(revision.id),
        "version": revision.version,
        "observed_at": revision.observed_at.isoformat(),
        "proposal_file_id": str(proposal_file.id),
        "entity_count": len(specs),
        "schema": RECONSTRUCTION_SCHEMA,
    }


def _load_proposal(file: FileAsset) -> dict[str, Any]:
    if file.size_bytes <= 0 or file.size_bytes > MAX_RECONSTRUCTION_PROPOSAL_BYTES:
        raise OperationValidationError("reconstruction artifact exceeds the 1 MiB limit")
    content = get_object_storage().get(file.blob_key)
    if len(content) != file.size_bytes or hashlib.sha256(content).hexdigest() != file.content_hash:
        raise OperationValidationError("reconstruction artifact failed stored-byte verification")
    try:
        value = json.loads(content.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise OperationValidationError(
            "reconstruction artifact is not valid unique-key JSON"
        ) from exc
    if (
        not isinstance(value, dict)
        or not _REQUIRED_TOP_LEVEL_KEYS.issubset(value)
        or set(value) - _REQUIRED_TOP_LEVEL_KEYS - _OPTIONAL_TOP_LEVEL_KEYS
    ):
        raise OperationValidationError("reconstruction artifact has an invalid top-level shape")
    if value.get("schema") != RECONSTRUCTION_SCHEMA:
        raise OperationValidationError("reconstruction artifact schema is unsupported")
    revision_name = value.get("revision_name")
    if not isinstance(revision_name, str) or not revision_name.strip() or len(revision_name) > 256:
        raise OperationValidationError("reconstruction artifact requires a bounded revision_name")
    if not isinstance(value.get("entities"), list):
        raise OperationValidationError("reconstruction artifact entities must be an array")
    return value


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _resolve_specs(
    proposal: dict[str, Any],
    *,
    allowed_entity_ids: set[uuid.UUID],
    output_files: dict[str, FileAsset],
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for index, raw in enumerate(proposal["entities"]):
        if not isinstance(raw, dict):
            raise OperationValidationError(f"reconstruction entities[{index}] must be an object")
        has_dimensions = "dimensions_m" in raw
        has_geometry = "geometry_artifact" in raw
        expected = _ENTITY_BASE_KEYS | (
            {"dimensions_m"} if has_dimensions else {"geometry_artifact"}
        )
        if has_dimensions == has_geometry or not (
            expected <= set(raw) <= expected | _ENTITY_OPTIONAL_KEYS
        ):
            raise OperationValidationError(
                f"reconstruction entities[{index}] must use dimensions_m or geometry_artifact"
            )
        try:
            entity_id = uuid.UUID(str(raw["entity_id"]))
        except (TypeError, ValueError) as exc:
            raise OperationValidationError(
                f"reconstruction entities[{index}] has an invalid entity_id"
            ) from exc
        if entity_id not in allowed_entity_ids:
            raise OperationValidationError(
                "reconstruction artifact references an entity outside the task"
            )
        spec = dict(raw)
        try:
            bindings = parse_visual_node_bindings(raw.get("visual_node_bindings"))
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        if bindings and not has_geometry:
            raise OperationValidationError(
                "reconstruction visual_node_bindings require geometry_artifact"
            )
        if any(binding["entity_id"] not in allowed_entity_ids for binding in bindings):
            raise OperationValidationError(
                "reconstruction visual_node_bindings reference an entity outside the task"
            )
        spec["visual_node_bindings"] = [
            {
                "entity_id": str(binding["entity_id"]),
                "node_path": binding["node_path"],
            }
            for binding in bindings
        ]
        if has_geometry:
            artifact_name = raw["geometry_artifact"]
            if not isinstance(artifact_name, str):
                raise OperationValidationError("reconstruction geometry artifact name is invalid")
            geometry_file = output_files.get(artifact_name)
            if geometry_file is None:
                raise OperationValidationError("reconstruction geometry artifact is unavailable")
            if geometry_file.content_type.split(";", 1)[0].strip().lower() != "model/gltf-binary":
                raise OperationValidationError(
                    "reconstruction geometry artifact must be model/gltf-binary"
                )
            spec.pop("geometry_artifact")
            spec["geometry_file_id"] = str(geometry_file.id)
        specs.append(spec)
    return specs


__all__ = [
    "MAX_RECONSTRUCTION_PROPOSAL_BYTES",
    "RECONSTRUCTION_SCHEMA",
    "parse_reconstruction_projection_config",
    "project_external_reconstruction",
]
