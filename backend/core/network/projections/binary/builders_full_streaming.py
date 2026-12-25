"""Bounded writer for the complete relational graph artifact."""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import sys
import tempfile
import time
import uuid
from array import array
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, TypedDict

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_FORMAT,
    NETWORK_GRAPH_BINARY_MAGIC,
)
from backend.core.network.projections.binary.keys import _artifact_key
from backend.core.network.projections.binary.open_analysis import (
    open_projection_analysis,
    with_open_metrics,
)
from backend.core.network.projections.binary.packing import (
    EDGE_EVIDENCE_CLASS_ARRAY,
    _epoch_or_nan,
)
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.core.network.projections.binary.space_queries import space_artifact_fields
from backend.core.network.projections.binary.streaming_queries import (
    _EDGES_SQL,
    stream_full_read,
    visible_community_count,
)
from backend.core.network.projections.binary.streaming_stages import (
    STAGED_NODES_SQL,
    full_read_stages,
)
from backend.core.network.projections.windows.space import SPACE_PROJECTION
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime.deadline import graph_sql_stage, record_graph_fetch_wait

_visible_community_count = visible_community_count

_CHUNK_SIZE = 4_096
_ARRAY_SPECS = (
    ("node_uuid", "B", "uint8"),
    ("node_x", "f", "float32"),
    ("node_y", "f", "float32"),
    ("node_degree", "I", "uint32"),
    ("node_pagerank", "f", "float32"),
    ("node_betweenness", "f", "float32"),
    ("node_community", "i", "int32"),
    ("node_lod_rank", "I", "uint32"),
    ("node_mention_count", "I", "uint32"),
    ("node_source_document_count", "I", "uint32"),
    ("node_entity_type_code", "I", "uint32"),
    ("node_valid_from", "d", "float64"),
    ("node_valid_to", "d", "float64"),
    ("edge_source_index", "I", "uint32"),
    ("edge_target_index", "I", "uint32"),
    ("edge_lod_rank", "I", "uint32"),
    ("edge_source_community", "i", "int32"),
    ("edge_target_community", "i", "int32"),
    ("edge_relationship_type_code", "I", "uint32"),
    ("edge_intra_community", "B", "uint8"),
    ("edge_valid_from", "d", "float64"),
    ("edge_valid_to", "d", "float64"),
    (EDGE_EVIDENCE_CLASS_ARRAY, "B", "uint8"),
)


class _Vocabulary(TypedDict):
    entity_types: list[str]
    relationship_types: list[str]


@dataclass
class StreamedArtifact:
    """A disk-backed artifact that can be uploaded without reading it back."""

    directory: str
    path: Path
    artifact: dict[str, Any]

    def open(self):
        return self.path.open("rb")

    def read(self) -> bytes:
        with self.open() as stream:
            return stream.read()

    def cleanup(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)


def _rows(
    session: Session,
    statement,
    projection_id: uuid.UUID,
    *,
    parameters: dict[str, Any] | None = None,
    stage: str | None = None,
) -> Iterator[tuple[Any, float]]:
    with graph_sql_stage(stage) if stage else nullcontext():
        started = time.perf_counter()
        result = stream_full_read(
            session,
            statement,
            {"projection_id": projection_id, **(parameters or {})},
            chunk=_CHUNK_SIZE,
        )
        execute_seconds = time.perf_counter() - started
        try:
            while True:
                started = time.perf_counter()
                try:
                    batch = result.fetchmany(_CHUNK_SIZE)
                finally:
                    fetch_seconds = time.perf_counter() - started
                    record_graph_fetch_wait(fetch_seconds)
                if not batch:
                    return
                for index, row in enumerate(batch):
                    yield row, execute_seconds + fetch_seconds if index == 0 else 0.0
                execute_seconds = 0.0
        finally:
            result.close()


def _flush_writer(writer: array, output) -> None:
    if len(writer) == 0:
        return
    packed = array(writer.typecode, writer)
    if sys.byteorder != "little":
        packed.byteswap()
    output.write(packed.tobytes())
    writer[:] = array(writer.typecode)


def _append(writer: array, value: int | float, output) -> None:
    writer.append(value)
    if len(writer) >= _CHUNK_SIZE:
        _flush_writer(writer, output)


def _write_array_files(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    directory: Path,
    progress_callback: Callable[..., None] | None = None,
) -> tuple[
    dict[str, int],
    dict[str, int],
    dict[str, int],
    _Vocabulary,
    dict[str, float | int],
]:
    open_analysis = open_projection_analysis(session, projection)
    writers: dict[str, tuple[array, Any]] = {}
    for name, typecode, _ in _ARRAY_SPECS:
        writers[name] = (array(typecode), (directory / name).open("wb"))
    node_count = edge_count = 0
    entity_types: list[str] = []
    entity_type_codes: dict[str, int] = {}
    relationship_types: list[str] = []
    relationship_type_codes: dict[str, int] = {}
    type_counts: dict[str, int] = {}
    relationship_type_counts: dict[str, int] = {}
    bounds = {
        "min_x": float("inf"),
        "min_y": float("inf"),
        "max_x": float("-inf"),
        "max_y": float("-inf"),
    }
    metric_max = {
        "degree": 0,
        "pagerank": 0.0,
        "betweenness": 0.0,
        "mention_count": 0,
    }

    def put(name: str, value: int | float) -> None:
        writer, output = writers[name]
        _append(writer, value, output)

    def spooled_bytes() -> int:
        return sum(path.stat().st_size for path in directory.iterdir() if path.name != "artifact")

    try:
        db_wait_seconds = 0.0
        if progress_callback is not None:
            progress_callback(
                "binary_node_read",
                items=0,
                total=projection.node_count,
                current_sql="network_graph_projection_nodes",
                force=True,
            )
        for row, fetch_seconds in _rows(
            session, STAGED_NODES_SQL, projection.id, stage="binary_node_read"
        ):
            row = with_open_metrics(row, open_analysis)
            db_wait_seconds += fetch_seconds
            node_count += 1
            entity_id = uuid.UUID(str(row.entity_id))
            uuid_writer, uuid_output = writers["node_uuid"]
            uuid_writer.extend(entity_id.bytes)
            if len(uuid_writer) >= _CHUNK_SIZE:
                _flush_writer(uuid_writer, uuid_output)
            x, y = float(row.x or 0.0), float(row.y or 0.0)
            put("node_x", x)
            put("node_y", y)
            degree = int(row.degree or 0)
            pagerank = float(row.pagerank or 0.0)
            betweenness = float(row.betweenness or 0.0)
            mention_count = int(row.mention_count or 0)
            put("node_degree", degree)
            put("node_pagerank", pagerank)
            put("node_betweenness", betweenness)
            put("node_community", int(row.community or 0))
            put("node_lod_rank", int(row.lod_rank or 0))
            put("node_mention_count", mention_count)
            put("node_source_document_count", int(row.source_document_count or 0))
            entity_type = str(row.entity_type)
            code = entity_type_codes.get(entity_type)
            if code is None:
                code = len(entity_types)
                entity_type_codes[entity_type] = code
                entity_types.append(entity_type)
            type_counts[entity_type] = type_counts.get(entity_type, 0) + 1
            put("node_entity_type_code", code)
            put("node_valid_from", _epoch_or_nan(getattr(row, "valid_from", None)))
            put("node_valid_to", _epoch_or_nan(getattr(row, "valid_to", None)))
            bounds["min_x"] = min(bounds["min_x"], x)
            bounds["min_y"] = min(bounds["min_y"], y)
            bounds["max_x"] = max(bounds["max_x"], x)
            bounds["max_y"] = max(bounds["max_y"], y)
            metric_max["degree"] = max(metric_max["degree"], degree)
            metric_max["pagerank"] = max(metric_max["pagerank"], pagerank)
            metric_max["betweenness"] = max(metric_max["betweenness"], betweenness)
            metric_max["mention_count"] = max(metric_max["mention_count"], mention_count)
            if progress_callback is not None and node_count % _CHUNK_SIZE == 0:
                progress_callback(
                    "binary_node_read",
                    items=node_count,
                    total=projection.node_count,
                    bytes_written=spooled_bytes(),
                    db_wait_seconds=db_wait_seconds,
                    current_sql="network_graph_projection_nodes",
                )
        if progress_callback is not None:
            progress_callback(
                "binary_node_read",
                items=node_count,
                total=node_count,
                bytes_written=spooled_bytes(),
                db_wait_seconds=db_wait_seconds,
                current_sql="network_graph_projection_nodes",
                force=True,
            )

        db_wait_seconds = 0.0
        if progress_callback is not None:
            progress_callback(
                "binary_edge_read",
                items=0,
                total=projection.edge_count,
                current_sql="network_graph_projection_edges",
                force=True,
            )
        for row, fetch_seconds in _rows(
            session, _EDGES_SQL, projection.id, stage="binary_edge_read"
        ):
            row = with_open_metrics(row, open_analysis)
            db_wait_seconds += fetch_seconds
            edge_count += 1
            put("edge_source_index", int(row.source_index))
            put("edge_target_index", int(row.target_index))
            put("edge_lod_rank", int(row.lod_rank or 0))
            put("edge_source_community", int(row.source_community or 0))
            put("edge_target_community", int(row.target_community or 0))
            relationship_type = str(row.relationship_type)
            code = relationship_type_codes.get(relationship_type)
            if code is None:
                code = len(relationship_types)
                relationship_type_codes[relationship_type] = code
                relationship_types.append(relationship_type)
            relationship_type_counts[relationship_type] = (
                relationship_type_counts.get(relationship_type, 0) + 1
            )
            put("edge_relationship_type_code", code)
            put("edge_intra_community", 1 if row.intra_community else 0)
            put("edge_valid_from", row.valid_from.timestamp() if row.valid_from else float("nan"))
            put("edge_valid_to", row.valid_to.timestamp() if row.valid_to else float("nan"))
            put(EDGE_EVIDENCE_CLASS_ARRAY, 1 if row.evidence_class else 0)
            if progress_callback is not None and edge_count % _CHUNK_SIZE == 0:
                progress_callback(
                    "binary_edge_read",
                    items=edge_count,
                    total=projection.edge_count,
                    bytes_written=spooled_bytes(),
                    db_wait_seconds=db_wait_seconds,
                    current_sql="network_graph_projection_edges",
                )
        if progress_callback is not None:
            progress_callback(
                "binary_edge_read",
                items=edge_count,
                total=edge_count,
                bytes_written=spooled_bytes(),
                db_wait_seconds=db_wait_seconds,
                current_sql="network_graph_projection_edges",
                force=True,
            )
    finally:
        for writer, output in writers.values():
            _flush_writer(writer, output)
            output.close()
    counts = {"nodes": node_count, "edges": edge_count}
    return (
        counts,
        type_counts,
        relationship_type_counts,
        {"entity_types": entity_types, "relationship_types": relationship_types},
        {**bounds, **metric_max},
    )


def _assemble(
    session: Session,
    directory: Path,
    *,
    projection: NetworkGraphProjection,
    counts: dict[str, int],
    community_count: int,
    type_counts: dict[str, int],
    relationship_type_counts: dict[str, int],
    vocab: _Vocabulary,
    metrics: dict[str, float | int],
    space_header: dict[str, Any],
    progress_callback: Callable[..., None] | None = None,
) -> StreamedArtifact:
    node_count, edge_count = counts["nodes"], counts["edges"]
    bounds = {key: metrics[key] for key in ("min_x", "min_y", "max_x", "max_y")}
    header: dict[str, Any] = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        **space_header,
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "projection_id": str(projection.id),
        "project_id": str(projection.project_id),
        "node_count": node_count,
        "edge_count": edge_count,
        "community_count": community_count,
        "entity_types": vocab["entity_types"],
        "relationship_types": vocab["relationship_types"],
        "type_counts": type_counts,
        "relationship_type_counts": relationship_type_counts,
        "bounds": bounds if node_count else {"min_x": -1, "min_y": -1, "max_x": 1, "max_y": 1},
        "metric_max": {
            key: metrics[key] for key in ("degree", "pagerank", "betweenness", "mention_count")
        },
        "node_id_encoding": "uuid16",
        "arrays": [
            [
                name,
                array_type,
                node_count
                if name.startswith("node_") and name != "node_uuid"
                else node_count * 16
                if name == "node_uuid"
                else edge_count,
            ]
            for name, _, array_type in _ARRAY_SPECS
        ],
    }
    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    output_path = directory / "artifact"
    digest = hashlib.sha256()
    with output_path.open("wb") as output:

        def write(data: bytes) -> None:
            output.write(data)
            digest.update(data)

        write(NETWORK_GRAPH_BINARY_MAGIC)
        write(struct.pack("<I", len(header_bytes)))
        write(header_bytes)
        padding = (4 - (output.tell() % 4)) % 4
        if padding:
            write(b" " * padding)
        arrays_written = 0
        for name, _, array_type in _ARRAY_SPECS:
            if array_type != "uint8":
                padding = (4 - (output.tell() % 4)) % 4
                if padding:
                    write(b"\0" * padding)
            with (directory / name).open("rb") as source:
                for chunk in iter(lambda: source.read(64 * 1024), b""):
                    output.write(chunk)
                    digest.update(chunk)
                output.flush()
            if progress_callback is not None:
                arrays_written += 1
                progress_callback(
                    "binary_pack_write",
                    items=arrays_written,
                    total=len(_ARRAY_SPECS),
                    bytes_written=output.tell(),
                    current_sql="object_storage_payload",
                    force=arrays_written == len(_ARRAY_SPECS),
                )
    artifact = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "blob_key": _artifact_key(projection, digest.hexdigest(), space=SPACE_PROJECTION),
        "byte_size": output_path.stat().st_size,
        "sha256": digest.hexdigest(),
        "projection_id": str(projection.id),
        "node_count": node_count,
        "edge_count": edge_count,
        "include_labels": False,
        "node_id_encoding": "uuid16",
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        **space_artifact_fields(projection, space=SPACE_PROJECTION),
    }
    return StreamedArtifact(str(directory), output_path, artifact)


def build_network_graph_binary_artifact_stream(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    progress_callback: Callable[..., None] | None = None,
) -> StreamedArtifact:
    """Build the complete relational artifact with bounded Python memory."""
    prepare_binary_read(session, projection)
    directory = Path(tempfile.mkdtemp(prefix="lodge-network-artifact-"))
    try:
        with full_read_stages(
            session,
            projection.id,
            progress_callback=progress_callback,
        ):
            counts, type_counts, relationship_type_counts, vocab, metrics = _write_array_files(
                session,
                projection=projection,
                directory=directory,
                progress_callback=progress_callback,
            )
            with graph_sql_stage("binary_community_count"):
                community_count = int(
                    session.execute(
                        text("SELECT count(DISTINCT community) FROM pg_temp.lodge_binary_nodes")
                    ).scalar_one()
                )
        open_analysis = open_projection_analysis(session, projection)
        if open_analysis is not None:
            community_count = len(open_analysis.communities)
        return _assemble(
            session,
            directory,
            projection=projection,
            counts=counts,
            community_count=community_count,
            type_counts=type_counts,
            relationship_type_counts=relationship_type_counts,
            vocab=vocab,
            metrics=metrics,
            space_header={"coordinate_space": SPACE_PROJECTION},
            progress_callback=progress_callback,
        )
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise


__all__ = ["StreamedArtifact", "build_network_graph_binary_artifact_stream"]
