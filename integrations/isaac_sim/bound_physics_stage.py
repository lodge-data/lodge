"""Resolve ontology identities and immutable continuations in closed USD stages."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Iterable

try:
    from .articulation_contract import (
        ENTITY_ID_ATTRIBUTE,
        layer_asset_dependencies,
        validate_composition_closed_usda,
    )
except ImportError:
    from articulation_contract import (  # type: ignore[no-redef]
        ENTITY_ID_ATTRIBUTE,
        layer_asset_dependencies,
        validate_composition_closed_usda,
    )

OBSERVATION_PRIM_RELATIONSHIP = "lodge:observationPrim"
CONTINUED_STAGE_OUTPUT = "continued_scene.usda"


def entity_root(stage: Any, entity_id: str) -> Any:
    matches = _entity_roots(stage, entity_id)
    if len(matches) != 1:
        raise ValueError("physics scene must identify exactly one requested entity")
    return matches[0]


def observation_prim(stage: Any, root: Any) -> Any:
    relationship = root.GetRelationship(OBSERVATION_PRIM_RELATIONSHIP)
    targets = relationship.GetTargets() if relationship.IsValid() else []
    if len(targets) != 1:
        raise ValueError("physics scene entity must declare exactly one observation prim")
    target = stage.GetPrimAtPath(targets[0])
    root_path = str(root.GetPath())
    target_path = str(target.GetPath())
    if not target.IsValid() or not target_path.startswith(f"{root_path}/"):
        raise ValueError("physics scene observation prim must be beneath its entity")
    return target


def bound_stage_entities(stage: Any, entity_ids: Iterable[str]) -> list[dict[str, str]]:
    records = []
    for entity_id in sorted(set(entity_ids)):
        matches = _entity_roots(stage, entity_id)
        if not matches:
            continue
        if len(matches) != 1:
            raise ValueError("physics scene must identify exactly one requested entity")
        root = matches[0]
        records.append(
            {
                "entity_id": entity_id,
                "prim_path": str(observation_prim(stage, root).GetPath()),
            }
        )
    return records


def _entity_roots(stage: Any, entity_id: str) -> list[Any]:
    matches = []
    for prim in stage.Traverse():
        attribute = prim.GetAttribute(ENTITY_ID_ATTRIBUTE)
        if attribute.IsValid() and attribute.Get() == entity_id:
            matches.append(prim)
    return matches


def export_continued_stage(
    stage: Any,
    task_directory: Path,
    transient_prim_paths: Iterable[str] = (),
) -> dict[str, Any]:
    """Export the already closed root layer with newly authored physical state."""

    output_dir = task_directory / "outputs"
    output_dir.mkdir(mode=0o700, exist_ok=True)
    output_path = output_dir / CONTINUED_STAGE_OUTPUT
    if output_path.exists():
        raise ValueError("continued physics stage output already exists")
    _remove_transient_prims(stage, transient_prim_paths)
    layer = stage.GetRootLayer()
    dependencies = layer_asset_dependencies(layer)
    if dependencies:
        raise ValueError("continued physics stage retained external dependencies")
    if not layer.Export(str(output_path)):
        raise RuntimeError("continued physics stage could not be exported")
    validate_composition_closed_usda(output_path)
    digest = hashlib.sha256()
    with output_path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "name": CONTINUED_STAGE_OUTPUT,
        "path": f"outputs/{CONTINUED_STAGE_OUTPUT}",
        "filename": CONTINUED_STAGE_OUTPUT,
        "content_type": "model/vnd.usda",
        "size_bytes": output_path.stat().st_size,
        "sha256": digest.hexdigest(),
    }


def _remove_transient_prims(stage: Any, paths: Iterable[str]) -> None:
    ordered = sorted(set(paths), key=lambda path: (path.count("/"), path), reverse=True)
    for path in ordered:
        if not path.startswith("/World/"):
            raise ValueError("transient prim path must identify a child beneath /World")
        if not stage.RemovePrim(path):
            raise ValueError(f"transient prim could not be removed: {path}")


__all__ = [
    "CONTINUED_STAGE_OUTPUT",
    "OBSERVATION_PRIM_RELATIONSHIP",
    "bound_stage_entities",
    "entity_root",
    "export_continued_stage",
    "observation_prim",
]
