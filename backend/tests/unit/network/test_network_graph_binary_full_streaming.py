"""Contracts for the bounded relational full-artifact writer."""

from __future__ import annotations

import hashlib
import math
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.binary import cache_full
from backend.core.network.projections.binary.builders_aux_streaming import _assemble
from backend.core.network.projections.binary.builders_full import (
    build_network_graph_binary_artifact,
)
from backend.core.network.projections.binary.builders_full_streaming import (
    build_network_graph_binary_artifact_stream,
)
from backend.core.network.projections.binary.builders_full_variants import (
    build_network_graph_binary_artifact_variant_stream,
)
from backend.core.network.projections.binary.cache_metadata import (
    put_blob_with_rollback_cleanup,
)
from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_FORMAT
from backend.core.network.projections.binary.exclusion import NO_EXCLUSION
from backend.tests.unit.network.test_network_graph_binary_space_builders import (
    _header,
    _read_float32,
    _seed,
)

pytestmark = pytest.mark.unit


def test_full_relational_artifact_stream_is_complete_and_disk_backed(
    db_session: Session,
    project,
) -> None:
    projection, _south, _north, _unplaced = _seed(db_session, project)
    streamed = build_network_graph_binary_artifact_stream(
        db_session,
        projection=projection,
    )
    try:
        assert streamed.path.is_file()
        assert streamed.artifact["node_count"] == projection.node_count
        assert streamed.artifact["edge_count"] == projection.edge_count
        payload = streamed.read()
        header = _header(payload)
        assert header["node_count"] == projection.node_count
        assert header["edge_count"] == projection.edge_count
        assert header["node_id_encoding"] == "uuid16"
        assert header["arrays"][0] == ["node_uuid", "uint8", projection.node_count * 16]
        assert len(_read_float32(payload, header, "node_x")) == projection.node_count
        assert len(_read_float32(payload, header, "node_y")) == projection.node_count
        assert streamed.artifact["byte_size"] == len(payload)
        assert streamed.artifact["sha256"]
        assert struct.unpack_from("<I", payload, 8)[0] > 0
    finally:
        streamed.cleanup()
    assert not streamed.path.exists()


def test_full_stream_reads_are_planned_for_the_whole_result(
    db_session: Session,
    project,
) -> None:
    """A server-side cursor is planned for its first rows unless told otherwise;
    the branch edge read ran past 1000 s that way and 148 s planned whole."""
    from sqlalchemy import event

    projection, _south, _north, _unplaced = _seed(db_session, project)
    statements: list[str] = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture)
    try:
        streamed = build_network_graph_binary_artifact_stream(db_session, projection=projection)
        streamed.cleanup()
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture)
    plan_sets = [i for i, s in enumerate(statements) if "cursor_tuple_fraction" in s]
    node_read = next(
        i
        for i, s in enumerate(statements)
        if "pg_temp.lodge_binary_nodes" in s and s.lstrip().upper().startswith("SELECT")
    )
    assert plan_sets, "no full-read plan setting was issued"
    assert plan_sets[0] < node_read


def test_id_map_header_streams_raw_labels_and_hashes_final_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    array_path = tmp_path / "node_uuid"
    labels_path = tmp_path / "node_labels"
    array_path.write_bytes(bytes(range(32)))
    labels_path.write_bytes(b'["Ada", "Lovelace"]')
    projection = SimpleNamespace(
        id="projection",
        project_id="project",
        graph_signature="signature",
        layout_algorithm="layout",
        tenant_id=None,
    )

    def reject_full_read(_path: Path) -> bytes:
        raise AssertionError("raw JSON fields must be copied in bounded chunks")

    monkeypatch.setattr(Path, "read_bytes", reject_full_read)
    streamed = _assemble(
        SimpleNamespace(),
        tmp_path,
        projection=projection,
        artifact_kind="id_map",
        counts={"nodes": 2, "edges": 0},
        header={},
        specs=(("node_uuid", "B", "uint8", "node"),),
        key_factory=lambda _projection, digest: f"ids-{digest[:8]}",
        progress_callback=None,
        raw_json_fields={"node_labels": labels_path},
    )
    try:
        payload = streamed.read()
        header = _header(payload)
        assert header["node_labels"] == ["Ada", "Lovelace"]
        assert streamed.artifact["sha256"] == hashlib.sha256(payload).hexdigest()
        header_size = struct.unpack_from("<I", payload, 8)[0]
        assert payload[12 + header_size] in (0, 32)
    finally:
        streamed.cleanup()


def test_cached_artifact_probe_does_not_download_when_data_is_not_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "blob_key": "graph/cached.bin",
        "node_count": 1,
        "edge_count": 0,
        "include_labels": True,
    }

    class StorageProbe:
        def get(self, _key: str) -> bytes:
            raise AssertionError("cached return_data=False must not download the payload")

        def stored_size(self, key: str) -> int:
            assert key == artifact["blob_key"]
            return 128

    monkeypatch.setattr(cache_full, "_stored_full_artifact", lambda *_args, **_kwargs: artifact)
    monkeypatch.setattr(
        cache_full,
        "_artifact_matches_projection",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(cache_full, "get_object_storage", lambda: StorageProbe())

    data, returned = cache_full.ensure_network_graph_binary_artifact(
        SimpleNamespace(),
        projection=SimpleNamespace(),
        exclusion=NO_EXCLUSION,
        return_data=False,
    )

    assert data == b""
    assert returned is artifact


def test_streaming_artifact_preserves_legacy_slim_semantics(
    db_session: Session,
    project,
) -> None:
    projection, _south, _north, _unplaced = _seed(db_session, project)
    legacy_payload, _legacy_artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        include_labels=False,
    )
    streamed = build_network_graph_binary_artifact_stream(
        db_session,
        projection=projection,
    )
    try:
        legacy_header = _header(legacy_payload)
        streamed_payload = streamed.read()
        streamed_header = _header(streamed_payload)
        for key in (
            "node_count",
            "edge_count",
            "projection_id",
            "graph_signature",
            "layout_algorithm",
        ):
            assert streamed_header[key] == legacy_header[key]
        assert [spec[0] for spec in streamed_header["arrays"]] == [
            spec[0] for spec in legacy_header["arrays"]
        ]
        for name in ("node_x", "node_y"):
            expected = _read_float32(legacy_payload, legacy_header, name)
            actual = _read_float32(streamed_payload, streamed_header, name)
            assert len(actual) == len(expected)
            assert all(
                math.isclose(left, right, rel_tol=1e-6, abs_tol=1e-6)
                for left, right in zip(actual, expected, strict=True)
            )
    finally:
        streamed.cleanup()


def test_label_variant_matches_legacy_node_identity_and_labels(
    db_session: Session,
    project,
) -> None:
    projection, _south, _north, _unplaced = _seed(db_session, project)
    legacy_payload, legacy_artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        include_labels=True,
    )
    streamed = build_network_graph_binary_artifact_variant_stream(
        db_session,
        projection=projection,
        include_labels=True,
        color_property=None,
    )
    try:
        legacy_header = _header(legacy_payload)
        streamed_header = _header(streamed.read())
        assert streamed.artifact["node_count"] == legacy_artifact["node_count"]
        assert streamed_header["node_count"] == legacy_header["node_count"]
        assert streamed_header["edge_count"] == legacy_header["edge_count"]
        assert streamed_header["node_ids"] == legacy_header["node_ids"]
        assert streamed_header["node_labels"] == legacy_header["node_labels"]
        assert streamed_header["node_id_encoding"] == "json"
    finally:
        streamed.cleanup()


def test_new_blob_is_removed_when_metadata_transaction_rolls_back(db_session: Session) -> None:
    class Storage:
        def __init__(self) -> None:
            self.keys: set[str] = set()
            self.deleted: list[str] = []

        def exists(self, key: str) -> bool:
            return key in self.keys

        def put(self, key: str, _data: bytes, *, content_type: str) -> None:
            del content_type
            self.keys.add(key)

        def delete(self, key: str) -> None:
            self.deleted.append(key)
            self.keys.discard(key)

    storage = Storage()
    db_session.execute(text("SELECT 1"))
    put_blob_with_rollback_cleanup(
        db_session,
        storage,
        "graph/new.bin",
        b"payload",
        content_type="application/octet-stream",
    )
    db_session.rollback()

    assert storage.deleted == ["graph/new.bin"]
    assert storage.keys == set()


def test_new_blob_survives_metadata_commit(db_session: Session) -> None:
    class Storage:
        def __init__(self) -> None:
            self.keys: set[str] = set()

        def exists(self, key: str) -> bool:
            return key in self.keys

        def put(self, key: str, _data: bytes, *, content_type: str) -> None:
            del content_type
            self.keys.add(key)

        def delete(self, key: str) -> None:
            self.keys.discard(key)

    storage = Storage()
    db_session.execute(text("SELECT 1"))
    put_blob_with_rollback_cleanup(
        db_session,
        storage,
        "graph/committed.bin",
        b"payload",
        content_type="application/octet-stream",
    )
    db_session.commit()

    assert storage.keys == {"graph/committed.bin"}
