from __future__ import annotations

import json
import struct

import pytest

from backend.core.spatial.glb_geometry import glb_node_frames


def test_node_frame_extraction_rejects_invalid_child_reference() -> None:
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "Assembly", "children": [99]}],
    }
    payload = _glb(document)

    with pytest.raises(ValueError, match="invalid node"):
        glb_node_frames(
            payload,
            node_paths=[["Assembly"], ["Assembly", "CameraMount"]],
        )


def _glb(document: dict[str, object]) -> bytes:
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * ((4 - len(encoded) % 4) % 4)
    total = 12 + 8 + len(encoded)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<I4s", len(encoded), b"JSON")
        + encoded
    )
