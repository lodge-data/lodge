"""Disk-backed overview and id-map builders.

These artifacts are also generated during materialization.  They must not turn
the first-paint cache into an implicit ``.all()`` over the whole projection.
Rows are fetched in bounded server-cursor batches and each typed array is
spooled separately before the small format header is written.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import tempfile
import uuid
from array import array
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.binary.builders_full_streaming import (
    StreamedArtifact,
    _append,
    _flush_writer,
    _rows,
    _visible_community_count,
)
from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_FORMAT,
    NETWORK_GRAPH_BINARY_MAGIC,
    NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT,
)
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.binary.keys import _ids_artifact_key, _overview_artifact_key
from backend.core.network.projections.binary.open_analysis import (
    open_projection_analysis,
    with_open_metrics,
)
from backend.core.network.projections.binary.packing import (
    EDGE_EVIDENCE_CLASS_ARRAY,
    _epoch_or_nan,
)
from backend.core.network.projections.binary.queries import _OPEN_ENTITY_PREDICATE
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.core.network.projections.binary.space_queries import (
    space_artifact_fields,
)
from backend.core.network.projections.binary.streaming_queries import _EDGES_SQL
from backend.core.network.projections.binary.streaming_stages import overview_read_stages
from backend.core.network.projections.profile_labels import (
    projection_profile_label_join_sql,
)
from backend.core.network.projections.windows.loader import _full_projection_nodes_sql
from backend.core.network.projections.windows.space import SPACE_PROJECTION
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

_CHUNK = 4096
_OVERVIEW_SPECS = (
    ("node_x", "f", "float32", "node"),
    ("node_y", "f", "float32", "node"),
    ("node_degree", "I", "uint32", "node"),
    ("node_pagerank", "f", "float32", "node"),
    ("node_community", "i", "int32", "node"),
    ("node_mention_count", "I", "uint32", "node"),
    ("node_entity_type_code", "I", "uint32", "node"),
    ("node_valid_from", "d", "float64", "node"),
    ("node_valid_to", "d", "float64", "node"),
    ("edge_source_index", "I", "uint32", "edge"),
    ("edge_target_index", "I", "uint32", "edge"),
    ("edge_lod_rank", "I", "uint32", "edge"),
    ("edge_relationship_type_code", "I", "uint32", "edge"),
    ("edge_valid_from", "d", "float64", "edge"),
    ("edge_valid_to", "d", "float64", "edge"),
    (EDGE_EVIDENCE_CLASS_ARRAY, "B", "uint8", "edge"),
)
_ID_LABELS_SQL = f"""
        SELECT pn.entity_id,
               COALESCE(NULLIF(ep.display_name, ''), e.canonical_name) AS canonical_name
        FROM network_graph_projection_nodes pn
        JOIN entities e ON e.id = pn.entity_id
{projection_profile_label_join_sql(open_only=True)}
        WHERE pn.projection_id = :projection_id AND e.archived_at IS NULL{_OPEN_ENTITY_PREDICATE}
        ORDER BY pn.lod_rank, pn.entity_id
    """


def _new_writers(directory: Path, specs: tuple[tuple[str, str, str, str], ...]):
    return {
        name: (array(typecode), (directory / name).open("wb")) for name, typecode, _, _ in specs
    }


def _assemble(
    session: Session,
    directory: Path,
    *,
    projection: NetworkGraphProjection,
    artifact_kind: str,
    counts: dict[str, int],
    header: dict[str, Any],
    specs: tuple[tuple[str, str, str, str], ...],
    key_factory: Callable[[NetworkGraphProjection, str], str],
    progress_callback: Callable[..., None] | None,
    raw_json_fields: dict[str, Path] | None = None,
) -> StreamedArtifact:
    node_count, edge_count = counts["nodes"], counts["edges"]
    header.update(
        {
            "format": NETWORK_GRAPH_BINARY_FORMAT,
            "graph_signature": projection.graph_signature,
            "layout_algorithm": projection.layout_algorithm,
            "projection_id": str(projection.id),
            "project_id": str(projection.project_id),
            "render_mode": artifact_kind,
            "node_count": node_count,
            "edge_count": edge_count,
            "arrays": [
                [
                    name,
                    array_type,
                    node_count * 16
                    if name == "node_uuid"
                    else node_count
                    if kind == "node"
                    else edge_count,
                ]
                for name, _, array_type, kind in specs
            ],
        }
    )
    raw_json_fields = raw_json_fields or {}
    header_bytes = json.dumps(header, separators=(",", ":")).encode()
    header_length = len(header_bytes)
    if raw_json_fields:
        header_length = len(header_bytes) - 1 + 1 + 1
        for index, (name, path) in enumerate(raw_json_fields.items()):
            header_length += (1 if index else 0) + len(json.dumps(name).encode()) + 1
            header_length += path.stat().st_size
    if header_length > 0xFFFFFFFF:
        raise ValueError("network graph artifact header exceeds uint32 length")
    output_path = directory / "artifact"
    digest = hashlib.sha256()
    with output_path.open("wb") as output:

        def write(data: bytes) -> None:
            output.write(data)
            digest.update(data)

        write(NETWORK_GRAPH_BINARY_MAGIC)
        write(struct.pack("<I", header_length))
        write(header_bytes[:-1] if raw_json_fields else header_bytes)
        if raw_json_fields:
            write(b",")
            for index, (name, path) in enumerate(raw_json_fields.items()):
                if index:
                    write(b",")
                write(json.dumps(name).encode() + b":")
                with path.open("rb") as source:
                    for chunk in iter(lambda: source.read(64 * 1024), b""):
                        write(chunk)
            write(b"}")
        write(b" " * ((4 - output.tell() % 4) % 4))
        for index, (name, _, array_type, _) in enumerate(specs, 1):
            if array_type != "uint8":
                write(b"\0" * ((4 - output.tell() % 4) % 4))
            with (directory / name).open("rb") as source:
                for chunk in iter(lambda: source.read(64 * 1024), b""):
                    write(chunk)
            if progress_callback is not None:
                progress_callback(
                    "binary_pack_write",
                    items=index,
                    total=len(specs),
                    bytes_written=output.tell(),
                    current_sql="object_storage_payload",
                    force=index == len(specs),
                )
    digest_hex = digest.hexdigest()
    artifact = {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "blob_key": key_factory(projection, digest_hex),
        "byte_size": output_path.stat().st_size,
        "sha256": digest_hex,
        "projection_id": str(projection.id),
        "node_count": node_count,
        "edge_count": edge_count,
        "include_labels": artifact_kind == "id_map",
        "node_id_encoding": "uuid16" if artifact_kind == "id_map" else "none",
        "render_mode": artifact_kind,
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        **space_artifact_fields(projection, space=SPACE_PROJECTION),
    }
    return StreamedArtifact(str(directory), output_path, artifact)


def build_network_graph_binary_overview_artifact_stream(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    progress_callback: Callable[..., None] | None = None,
) -> StreamedArtifact:
    open_analysis = open_projection_analysis(session, projection)
    prepare_binary_read(session, projection)
    directory = Path(tempfile.mkdtemp(prefix="lodge-network-overview-"))
    writers = _new_writers(directory, _OVERVIEW_SPECS)
    counts = {"nodes": 0, "edges": 0}
    entity_types: list[str] = []
    type_codes: dict[str, int] = {}
    relationship_types: list[str] = []
    relationship_codes: dict[str, int] = {}
    type_counts: dict[str, int] = {}
    relationship_counts: dict[str, int] = {}
    bounds = {
        "min_x": float("inf"),
        "min_y": float("inf"),
        "max_x": float("-inf"),
        "max_y": float("-inf"),
    }
    metric_max = {"degree": 0, "pagerank": 0.0, "mention_count": 0}
    db_wait_seconds = 0.0

    def report(stage: str, *, force: bool = False) -> None:
        if progress_callback is None:
            return
        progress_callback(
            stage,
            items=counts["nodes"] if stage == "binary_node_read" else counts["edges"],
            total=(
                counts["nodes"]
                if force and stage == "binary_node_read"
                else counts["edges"]
                if force
                else projection.node_count
                if stage == "binary_node_read"
                else min(projection.edge_count, NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT)
            ),
            bytes_written=sum(
                path.stat().st_size for path in directory.iterdir() if path.name != "artifact"
            ),
            db_wait_seconds=db_wait_seconds,
            current_sql=(
                "network_graph_projection_nodes"
                if stage == "binary_node_read"
                else "network_graph_projection_edges"
            ),
            force=force,
        )

    try:
        report("binary_node_read", force=True)
        node_statement = _full_projection_nodes_sql(extra_predicate=_OPEN_ENTITY_PREDICATE)
        for row, fetch_seconds in _rows(session, node_statement, projection.id):
            row = with_open_metrics(row, open_analysis)
            db_wait_seconds += fetch_seconds
            counts["nodes"] += 1
            x, y = float(row.x or 0), float(row.y or 0)
            _append(writers["node_x"][0], x, writers["node_x"][1])
            _append(writers["node_y"][0], y, writers["node_y"][1])
            values = {
                "node_degree": int(row.degree or 0),
                "node_pagerank": float(row.pagerank or 0),
                "node_community": int(row.community or 0),
                "node_mention_count": int(row.mention_count or 0),
            }
            for name, value in values.items():
                _append(writers[name][0], value, writers[name][1])
            entity_type = str(row.entity_type)
            code = type_codes.setdefault(entity_type, len(entity_types))
            if code == len(entity_types):
                entity_types.append(entity_type)
            type_counts[entity_type] = type_counts.get(entity_type, 0) + 1
            _append(writers["node_entity_type_code"][0], code, writers["node_entity_type_code"][1])
            for name, instant in (
                ("node_valid_from", getattr(row, "valid_from", None)),
                ("node_valid_to", getattr(row, "valid_to", None)),
            ):
                _append(writers[name][0], _epoch_or_nan(instant), writers[name][1])
            bounds["min_x"], bounds["min_y"] = min(bounds["min_x"], x), min(bounds["min_y"], y)
            bounds["max_x"], bounds["max_y"] = max(bounds["max_x"], x), max(bounds["max_y"], y)
            metric_max["degree"] = max(metric_max["degree"], values["node_degree"])
            metric_max["pagerank"] = max(metric_max["pagerank"], values["node_pagerank"])
            metric_max["mention_count"] = max(
                metric_max["mention_count"], values["node_mention_count"]
            )
            if counts["nodes"] % _CHUNK == 0:
                report("binary_node_read")
        report("binary_node_read", force=True)
        db_wait_seconds = 0.0
        report("binary_edge_read", force=True)
        edge_stages = overview_read_stages(
            session,
            projection.id,
            max_edges=NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT,
            progress_callback=progress_callback,
        )
        with edge_stages:
            for row, fetch_seconds in _rows(
                session, _EDGES_SQL, projection.id, stage="binary_edge_read"
            ):
                row = with_open_metrics(row, open_analysis)
                db_wait_seconds += fetch_seconds
                counts["edges"] += 1
                values = {
                    "edge_source_index": int(row.source_index),
                    "edge_target_index": int(row.target_index),
                    "edge_lod_rank": int(row.lod_rank or 0),
                    "edge_valid_from": row.valid_from.timestamp()
                    if row.valid_from
                    else float("nan"),
                    "edge_valid_to": row.valid_to.timestamp() if row.valid_to else float("nan"),
                    EDGE_EVIDENCE_CLASS_ARRAY: int(bool(row.evidence_class)),
                }
                relationship_type = str(row.relationship_type)
                code = relationship_codes.setdefault(relationship_type, len(relationship_types))
                if code == len(relationship_types):
                    relationship_types.append(relationship_type)
                relationship_counts[relationship_type] = (
                    relationship_counts.get(relationship_type, 0) + 1
                )
                values["edge_relationship_type_code"] = code
                for name, value in values.items():
                    _append(writers[name][0], value, writers[name][1])
                if counts["edges"] % _CHUNK == 0:
                    report("binary_edge_read")
        report("binary_edge_read", force=True)
        for writer, output in writers.values():
            _flush_writer(writer, output)
            output.close()
        exclusion = projection_artifact_exclusion(session, projection=projection)
        total_node_count = max(0, projection.node_count - exclusion.count)
        total_edge_count = max(0, projection.edge_count - exclusion.edge_count)
        header: dict[str, Any] = {
            "coordinate_space": SPACE_PROJECTION,
            "community_count": (
                len(open_analysis.communities)
                if open_analysis is not None
                else _visible_community_count(session, projection.id)
            ),
            "entity_types": entity_types,
            "relationship_types": relationship_types,
            "type_counts": type_counts,
            "relationship_type_counts": relationship_counts,
            "bounds": bounds
            if counts["nodes"]
            else {"min_x": -1, "min_y": -1, "max_x": 1, "max_y": 1},
            "metric_max": metric_max,
            "interaction_ready": False,
            "total_node_count": total_node_count,
            "total_edge_count": total_edge_count,
            "graph_window": {
                "mode": "overview",
                "max_nodes": counts["nodes"],
                "max_edges": NETWORK_GRAPH_BINARY_OVERVIEW_EDGE_COUNT,
                "has_more_nodes": total_node_count > counts["nodes"],
                "has_more_edges": total_edge_count > counts["edges"],
            },
        }
        return _assemble(
            session,
            directory,
            projection=projection,
            artifact_kind="overview",
            counts=counts,
            header=header,
            specs=_OVERVIEW_SPECS,
            key_factory=lambda p, digest: _overview_artifact_key(p, digest, space=SPACE_PROJECTION),
            progress_callback=progress_callback,
        )
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    finally:
        for writer, output in writers.values():
            if not output.closed:
                _flush_writer(writer, output)
                output.close()


def build_network_graph_binary_ids_artifact_stream(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    progress_callback: Callable[..., None] | None = None,
) -> StreamedArtifact:
    open_analysis = open_projection_analysis(session, projection)
    prepare_binary_read(session, projection)
    directory = Path(tempfile.mkdtemp(prefix="lodge-network-ids-"))
    output = (directory / "node_uuid").open("wb")
    labels = (directory / "node_labels").open("wb")
    labels.write(b"[")
    count = 0
    db_wait_seconds = 0.0
    try:
        if progress_callback is not None:
            progress_callback(
                "binary_node_read",
                items=0,
                total=projection.node_count,
                current_sql="network_graph_projection_nodes",
                force=True,
            )
        statement = text(_ID_LABELS_SQL)
        for row, fetch_seconds in _rows(session, statement, projection.id):
            db_wait_seconds += fetch_seconds
            output.write(uuid.UUID(str(row.entity_id)).bytes)
            if count:
                labels.write(b",")
            labels.write(json.dumps(str(row.canonical_name or row.entity_id)).encode())
            count += 1
            if count % _CHUNK == 0 and progress_callback is not None:
                progress_callback(
                    "binary_node_read",
                    items=count,
                    total=projection.node_count,
                    db_wait_seconds=db_wait_seconds,
                    current_sql="network_graph_projection_nodes",
                )
        output.close()
        labels.write(b"]")
        labels.close()
        if progress_callback is not None:
            progress_callback(
                "binary_node_read",
                items=count,
                total=count,
                db_wait_seconds=db_wait_seconds,
                current_sql="network_graph_projection_nodes",
                force=True,
            )
        exclusion = projection_artifact_exclusion(session, projection=projection)
        total_edge_count = max(0, projection.edge_count - exclusion.edge_count)
        header: dict[str, Any] = {
            "coordinate_space": SPACE_PROJECTION,
            "community_count": (
                len(open_analysis.communities)
                if open_analysis is not None
                else _visible_community_count(session, projection.id)
            ),
            "entity_types": [],
            "relationship_types": [],
            "type_counts": {},
            "relationship_type_counts": {},
            "interaction_ready": True,
            "node_id_encoding": "uuid16",
            "total_node_count": max(0, projection.node_count - exclusion.count),
            "total_edge_count": total_edge_count,
        }
        return _assemble(
            session,
            directory,
            projection=projection,
            artifact_kind="id_map",
            counts={"nodes": count, "edges": 0},
            header=header,
            specs=(("node_uuid", "B", "uint8", "node"),),
            key_factory=lambda p, digest: _ids_artifact_key(p, digest, space=SPACE_PROJECTION),
            progress_callback=progress_callback,
            raw_json_fields={"node_labels": directory / "node_labels"},
        )
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
