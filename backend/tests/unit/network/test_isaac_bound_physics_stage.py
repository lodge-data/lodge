from __future__ import annotations

import pytest

from integrations.isaac_sim.bound_physics_stage import (
    bound_stage_entities,
    entity_root,
    export_continued_stage,
    observation_prim,
)


class _Attribute:
    def __init__(self, value: object = None, *, valid: bool = True):
        self.value = value
        self.valid = valid

    def IsValid(self) -> bool:
        return self.valid

    def Get(self) -> object:
        return self.value


class _Relationship:
    def __init__(self, targets: list[str], *, valid: bool = True):
        self.targets = targets
        self.valid = valid

    def IsValid(self) -> bool:
        return self.valid

    def GetTargets(self) -> list[str]:
        return self.targets


class _Path:
    def __init__(self, value: str):
        self.value = value

    def __str__(self) -> str:
        return self.value


class _Prim:
    def __init__(self, path: str, *, entity_id: str | None = None, target: str | None = None):
        self.path = _Path(path)
        self.entity_id = entity_id
        self.target = target

    def GetAttribute(self, _name: str) -> _Attribute:
        return _Attribute(self.entity_id, valid=self.entity_id is not None)

    def GetRelationship(self, _name: str) -> _Relationship:
        return _Relationship([self.target] if self.target else [], valid=self.target is not None)

    def GetPath(self) -> _Path:
        return self.path

    def IsValid(self) -> bool:
        return True


class _Stage:
    def __init__(self, prims: list[_Prim]):
        self.prims = prims

    def Traverse(self) -> list[_Prim]:
        return self.prims

    def GetPrimAtPath(self, path: str) -> _Prim:
        return next(prim for prim in self.prims if str(prim.GetPath()) == str(path))


def test_stage_resolves_identity_to_declared_descendant_geometry() -> None:
    body = _Prim("/World/Entity/body")
    root = _Prim("/World/Entity", entity_id="entity-1", target="/World/Entity/body")
    stage = _Stage([root, body])

    assert entity_root(stage, "entity-1") is root
    assert observation_prim(stage, root) is body
    assert bound_stage_entities(stage, ["missing", "entity-1"]) == [
        {"entity_id": "entity-1", "prim_path": "/World/Entity/body"}
    ]


def test_observation_geometry_cannot_escape_entity() -> None:
    outside = _Prim("/World/Other/body")
    root = _Prim("/World/Entity", entity_id="entity-1", target="/World/Other/body")
    stage = _Stage([root, outside])

    with pytest.raises(ValueError, match="beneath its entity"):
        observation_prim(stage, root)


def test_identity_must_be_unique() -> None:
    stage = _Stage(
        [
            _Prim("/World/A", entity_id="duplicate"),
            _Prim("/World/B", entity_id="duplicate"),
        ]
    )

    with pytest.raises(ValueError, match="exactly one"):
        entity_root(stage, "duplicate")


def test_continued_stage_exports_closed_root_layer_without_flattening(
    tmp_path, monkeypatch
) -> None:
    class _Layer:
        def Export(self, path: str) -> bool:
            with open(path, "wb") as output:
                output.write(b"#usda 1.0\n")
            return True

    class _ExportStage:
        removed: list[str] = []

        def GetRootLayer(self) -> _Layer:
            return _Layer()

        def RemovePrim(self, path: str) -> bool:
            self.removed.append(path)
            return True

        def Flatten(self):
            raise AssertionError("an already closed stage must not be flattened again")

    monkeypatch.setattr(
        "integrations.isaac_sim.bound_physics_stage.layer_asset_dependencies",
        lambda _layer: set(),
    )
    monkeypatch.setattr(
        "integrations.isaac_sim.bound_physics_stage.validate_composition_closed_usda",
        lambda _path: None,
    )

    stage = _ExportStage()
    artifact = export_continued_stage(
        stage,
        tmp_path,
        ["/World/Transient", "/World/Transient/Child", "/World/Transient"],
    )

    assert artifact["size_bytes"] == 10
    assert stage.removed == ["/World/Transient/Child", "/World/Transient"]
    assert (tmp_path / "outputs" / "continued_scene.usda").read_bytes() == b"#usda 1.0\n"


def test_continued_stage_rejects_broad_transient_removal(tmp_path) -> None:
    class _Stage:
        def RemovePrim(self, _path: str) -> bool:
            raise AssertionError("broad path must be rejected before stage mutation")

    with pytest.raises(ValueError, match="beneath /World"):
        export_continued_stage(_Stage(), tmp_path, ["/World"])
