from __future__ import annotations

import hashlib

import pytest

from integrations.isaac_sim.task_input_artifacts import verified_input_path


def _request(name: str, content: bytes) -> dict[str, object]:
    return {
        "input_artifacts": [
            {
                "name": name,
                "path": f"inputs/{name}",
                "content_type": "model/vnd.usda",
                "size_bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        ]
    }


def test_verified_input_path_returns_hash_attested_task_file(tmp_path) -> None:
    content = b"#usda 1.0\n"
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    path = inputs / "physics_scene.usda"
    path.write_bytes(content)

    resolved = verified_input_path(
        tmp_path / "request.json",
        _request(path.name, content),
        name=path.name,
        content_types=frozenset({"model/vnd.usda"}),
    )

    assert resolved == path


def test_verified_input_path_rejects_changed_bytes(tmp_path) -> None:
    content = b"#usda 1.0\n"
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    path = inputs / "physics_scene.usda"
    path.write_bytes(b"changed")

    with pytest.raises(ValueError, match="failed verification"):
        verified_input_path(
            tmp_path / "request.json",
            _request(path.name, content),
            name=path.name,
            content_types=frozenset({"model/vnd.usda"}),
        )


def test_verified_input_path_rejects_symlink_escape(tmp_path) -> None:
    content = b"#usda 1.0\n"
    outside = tmp_path / "outside.usda"
    outside.write_bytes(content)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    path = inputs / "physics_scene.usda"
    path.symlink_to(outside)

    with pytest.raises(ValueError, match="unavailable"):
        verified_input_path(
            tmp_path / "request.json",
            _request(path.name, content),
            name=path.name,
            content_types=frozenset({"model/vnd.usda"}),
        )
