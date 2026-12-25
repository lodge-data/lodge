from __future__ import annotations

import io
import json
import zipfile

import pytest

from backend.modules.ontology.geo.site_model_archive import (
    SiteModelArchiveError,
    glb_visual_node_paths,
    site_model_archive_from_glb,
    validate_site_model_archive,
)


def _glb(document: dict[str, object] | None = None) -> bytes:
    document_bytes = json.dumps(
        document or {"asset": {"version": "2.0"}}, separators=(",", ":")
    ).encode()
    document_bytes += b" " * (-len(document_bytes) % 4)
    total = 20 + len(document_bytes)
    return (
        b"glTF"
        + (2).to_bytes(4, "little")
        + total.to_bytes(4, "little")
        + len(document_bytes).to_bytes(4, "little")
        + b"JSON"
        + document_bytes
    )


def test_glb_is_wrapped_as_a_local_site_model() -> None:
    result = site_model_archive_from_glb(_glb())

    assert result.root == "tileset.json"
    assert result.entries["model.glb"] == _glb()
    assert b'"uri":"model.glb"' in result.entries["tileset.json"]


def test_glb_visual_nodes_are_complete_unambiguous_scene_paths() -> None:
    payload = _glb(
        {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [
                {"name": "robot", "children": [1, 2]},
                {"name": "left_arm", "children": [3]},
                {"name": "right_arm"},
                {"name": "gripper"},
            ],
        }
    )

    assert glb_visual_node_paths(payload) == [
        ["robot"],
        ["robot", "left_arm"],
        ["robot", "left_arm", "gripper"],
        ["robot", "right_arm"],
    ]


def test_glb_visual_nodes_omit_ambiguous_names_and_their_children() -> None:
    payload = _glb(
        {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0, 1]}],
            "nodes": [
                {"name": "link", "children": [2]},
                {"name": "link"},
                {"name": "hidden_below_ambiguous_parent"},
            ],
        }
    )

    assert glb_visual_node_paths(payload) == []


def test_glb_visual_nodes_reject_a_cyclic_hierarchy() -> None:
    payload = _glb(
        {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [
                {"name": "robot", "children": [1]},
                {"name": "arm", "children": [0]},
            ],
        }
    )

    with pytest.raises(SiteModelArchiveError, match="hierarchy contains a cycle"):
        glb_visual_node_paths(payload)


def test_glb_visual_nodes_reject_an_excessively_deep_hierarchy() -> None:
    nodes = [
        {"name": f"node_{index}", **({"children": [index + 1]} if index < 32 else {})}
        for index in range(33)
    ]
    payload = _glb(
        {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": nodes,
        }
    )

    with pytest.raises(SiteModelArchiveError, match="exceeds 32 named levels"):
        glb_visual_node_paths(payload)


@pytest.mark.parametrize(
    "payload",
    [b"", b"not gltf", b"glTF" + (1).to_bytes(4, "little") + (12).to_bytes(4, "little")],
)
def test_glb_wrapper_rejects_invalid_binary(payload: bytes) -> None:
    with pytest.raises(SiteModelArchiveError, match="binary glTF|glTF 2.0"):
        site_model_archive_from_glb(payload)


def test_glb_wrapper_rejects_non_object_asset_metadata() -> None:
    with pytest.raises(SiteModelArchiveError, match="asset version"):
        site_model_archive_from_glb(_glb({"asset": []}))


def test_glb_wrapper_rejects_external_resources() -> None:
    with pytest.raises(SiteModelArchiveError, match="self-contained"):
        site_model_archive_from_glb(
            _glb(
                {
                    "asset": {"version": "2.0"},
                    "images": [{"uri": "https://example.com/texture.png"}],
                }
            )
        )


def _archive(files: dict[str, bytes | str]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for path, payload in files.items():
            archive.writestr(path, payload)
    return output.getvalue()


def _tileset(uri: str = "model.glb") -> str:
    return json.dumps(
        {
            "asset": {"version": "1.1", "copyright": "Customer survey"},
            "geometricError": 10,
            "root": {
                "boundingVolume": {"sphere": [0, 0, 0, 10]},
                "geometricError": 0,
                "content": {"uri": uri},
            },
        }
    )


def test_validates_complete_relative_tileset() -> None:
    result = validate_site_model_archive(
        _archive({"site/tileset.json": _tileset(), "site/model.glb": b"glTF"})
    )

    assert result.root == "site/tileset.json"
    assert result.copyright == "Customer survey"
    assert set(result.entries) == {"site/tileset.json", "site/model.glb"}


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("../tileset.json", "Unsafe archive path"),
        ("tileset.exe", "Unsupported file"),
    ],
)
def test_rejects_unsafe_archive_entries(path: str, message: str) -> None:
    with pytest.raises(SiteModelArchiveError, match=message):
        validate_site_model_archive(_archive({path: _tileset(), "model.glb": b"glTF"}))


@pytest.mark.parametrize("uri", ["https://example.com/model.glb", "../../model.glb"])
def test_rejects_content_outside_the_archive(uri: str) -> None:
    with pytest.raises(SiteModelArchiveError, match="archive-relative|escapes the archive"):
        validate_site_model_archive(
            _archive({"site/tileset.json": _tileset(uri), "model.glb": b"glTF"})
        )


def test_rejects_missing_referenced_content() -> None:
    with pytest.raises(SiteModelArchiveError, match="Missing referenced"):
        validate_site_model_archive(_archive({"tileset.json": _tileset()}))
