"""Disk-backed enrichment for labelled and colour-carrying full artifacts."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import struct
import tempfile
from array import array
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.network.projections.binary.builders_full_streaming import (
    StreamedArtifact,
    _rows,
    build_network_graph_binary_artifact_stream,
)
from backend.core.network.projections.binary.color_property import (
    COLOR_PROPERTY_KIND_CATEGORICAL,
    COLOR_PROPERTY_OVERFLOW_BUCKETS,
    MAX_COLOR_PROPERTY_DISTINCT_VALUES,
    NODE_COLOR_CODE_ARRAY,
    NODE_COLOR_VALUE_ARRAY,
    resolve_color_property,
)
from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_MAGIC
from backend.core.network.projections.binary.keys import _artifact_key
from backend.core.network.projections.binary.queries import (
    open_entity_predicate,
    open_property_value_predicate,
)
from backend.core.network.projections.binary.streaming_queries import (
    _LABEL_NODES_SQL_SOURCE,
    stream_full_read,
)
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

_CHUNK = 4096
_COLOR_ROWS = text(
    f"""
    WITH selected_values AS (
        SELECT DISTINCT ON (property_value.entity_id)
               property_value.entity_id,
               property_value.value_text,
               property_value.value_number
          FROM ontology_property_values property_value
          JOIN network_graph_projection_nodes selected_node
            ON selected_node.entity_id = property_value.entity_id
           AND selected_node.projection_id = :projection_id
          JOIN entities selected_entity ON selected_entity.id = property_value.entity_id
         WHERE property_value.property_name = :property_name
           AND property_value.project_id = :project_id
           AND property_value.tenant_id IS NOT DISTINCT FROM :tenant_id
           AND ({main_owned_sql("property_value", table="ontology_property_values")}
                OR {branch_owned_sql("property_value", table="ontology_property_values")})
           AND selected_entity.archived_at IS NULL
           {open_property_value_predicate("property_value")}
           {open_entity_predicate("selected_entity")}
         ORDER BY property_value.entity_id,
                  ({main_owned_sql("property_value", table="ontology_property_values")}) ASC
    )
    SELECT node.entity_id, selected_values.value_text, selected_values.value_number
      FROM network_graph_projection_nodes node
      JOIN entities entity_row ON entity_row.id = node.entity_id
      LEFT JOIN selected_values ON selected_values.entity_id = node.entity_id
     WHERE node.projection_id = :projection_id
       AND entity_row.archived_at IS NULL
       {open_entity_predicate("entity_row")}
     ORDER BY node.lod_rank ASC, node.entity_id ASC
    """
).bindparams(
    bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
    bindparam("project_id", type_=PG_UUID(as_uuid=True)),
    bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
    bindparam("project_branch_id", type_=PG_UUID(as_uuid=True)),
)
_COLOR_ROWS_UNORDERED = text(
    _COLOR_ROWS.text.replace("     ORDER BY node.lod_rank ASC, node.entity_id ASC\n", "")
).bindparams(*list(_COLOR_ROWS._bindparams.values()))
_COLOR_COUNTS = text(
    f"""
    SELECT color_values.value_text, count(*) AS value_count
      FROM ({_COLOR_ROWS_UNORDERED.text}) AS color_values
     WHERE color_values.value_text IS NOT NULL
     GROUP BY color_values.value_text
     ORDER BY count(*) DESC, color_values.value_text ASC
     LIMIT :color_probe_limit
    """
).bindparams(
    *list(_COLOR_ROWS._bindparams.values()),
    bindparam("color_probe_limit"),
)
_COLOR_DISTINCT = text(
    f"SELECT count(*) FROM (SELECT DISTINCT value_text FROM "
    f"({_COLOR_ROWS_UNORDERED.text}) AS color_values "
    "WHERE color_values.value_text IS NOT NULL) distinct_values"
).bindparams(*list(_COLOR_ROWS._bindparams.values()))


def _params(projection: NetworkGraphProjection, key: str) -> dict[str, Any]:
    return {
        "projection_id": projection.id,
        "project_id": projection.project_id,
        "tenant_id": projection.tenant_id,
        "project_branch_id": projection.project_branch_id,
        "property_name": key,
    }


def _write_labels(
    session: Session,
    projection: NetworkGraphProjection,
    directory: Path,
    progress_callback: Callable[..., None] | None,
) -> None:
    ids = (directory / "node_ids").open("wb")
    labels = (directory / "node_labels").open("wb")
    ids.write(b"[")
    labels.write(b"[")
    try:
        count = 0
        for row, _ in _rows(session, text(_LABEL_NODES_SQL_SOURCE), projection.id):
            if count:
                ids.write(b",")
                labels.write(b",")
            ids.write(json.dumps(str(row.entity_id)).encode())
            labels.write(json.dumps(str(row.canonical_name or row.entity_id)).encode())
            count += 1
            if progress_callback is not None and count % _CHUNK == 0:
                progress_callback("labels", items=count, total=projection.node_count)
        ids.write(b"]")
        labels.write(b"]")
        if progress_callback is not None:
            progress_callback("labels", items=count, total=count, force=True)
    finally:
        ids.close()
        labels.close()


def _write_color(
    session: Session,
    projection: NetworkGraphProjection,
    key: str,
    directory: Path,
    progress_callback: Callable[..., None] | None,
) -> tuple[dict[str, Any], list[Any]]:
    spec = resolve_color_property(session, projection=projection, key=key)
    params = _params(projection, spec.key)
    output = (directory / "node_color").open("wb")
    try:
        if spec.kind == COLOR_PROPERTY_KIND_CATEGORICAL:
            rows = session.execute(
                _COLOR_COUNTS,
                {**params, "color_probe_limit": MAX_COLOR_PROPERTY_DISTINCT_VALUES + 1},
            ).fetchmany(MAX_COLOR_PROPERTY_DISTINCT_VALUES + 1)
            counts = {str(row.value_text): int(row.value_count) for row in rows}
            dictionary = list(counts)[:MAX_COLOR_PROPERTY_DISTINCT_VALUES]
            code_by_value = {value: index + 1 for index, value in enumerate(dictionary)}
            distinct_count = int(session.execute(_COLOR_DISTINCT, params).scalar_one() or 0)
            for categorical_value in counts:
                if categorical_value not in code_by_value:
                    digest = hashlib.sha256(categorical_value.encode()).digest()
                    code_by_value[categorical_value] = (
                        MAX_COLOR_PROPERTY_DISTINCT_VALUES
                        + 1
                        + int.from_bytes(digest[:4], "big") % COLOR_PROPERTY_OVERFLOW_BUCKETS
                    )
            null_count = 0
            row_count = 0
            codes = array("B")
            result = stream_full_read(session, _COLOR_ROWS, params, chunk=_CHUNK)
            for row in result:
                raw_value = str(row.value_text) if row.value_text is not None else None
                code = 0 if raw_value is None else code_by_value.get(raw_value)
                if code is None:
                    assert raw_value is not None
                    digest = hashlib.sha256(raw_value.encode()).digest()
                    code = (
                        MAX_COLOR_PROPERTY_DISTINCT_VALUES
                        + 1
                        + (int.from_bytes(digest[:4], "big") % COLOR_PROPERTY_OVERFLOW_BUCKETS)
                    )
                null_count += code == 0
                codes.append(code)
                row_count += 1
                if len(codes) == _CHUNK:
                    codes.tofile(output)
                    codes = array("B")
                if progress_callback is not None and row_count % _CHUNK == 0:
                    progress_callback(
                        "color_property", items=row_count, total=projection.node_count
                    )
            if codes:
                codes.tofile(output)
            header = {
                "key": spec.key,
                "kind": spec.kind,
                "values": dictionary,
                "counts": [counts[value] for value in dictionary],
                "null_count": null_count,
                **(
                    {
                        "overflow_value_count": max(0, distinct_count - len(dictionary)),
                        "overflow_bucket_count": COLOR_PROPERTY_OVERFLOW_BUCKETS,
                    }
                    if distinct_count > len(dictionary)
                    else {}
                ),
            }
            return header, [NODE_COLOR_CODE_ARRAY, "uint8", row_count]
        values: list[float] = []
        minimum = math.inf
        maximum = -math.inf
        present_count = 0
        row_count = 0
        result = stream_full_read(session, _COLOR_ROWS, params, chunk=_CHUNK)
        for row in result:
            number = row.value_number
            numeric_value = (
                float(number) if number is not None and math.isfinite(float(number)) else math.nan
            )
            values.append(struct.unpack("<f", struct.pack("<f", numeric_value))[0])
            if not math.isnan(values[-1]):
                minimum = min(minimum, values[-1])
                maximum = max(maximum, values[-1])
                present_count += 1
            row_count += 1
            if len(values) == _CHUNK:
                array("f", values).tofile(output)
                values.clear()
                if progress_callback is not None:
                    progress_callback(
                        "color_property", items=row_count, total=projection.node_count
                    )
        if values:
            array("f", values).tofile(output)
        if progress_callback is not None:
            progress_callback("color_property", items=row_count, total=row_count, force=True)
        return {
            "key": spec.key,
            "kind": spec.kind,
            "min": minimum if present_count else None,
            "max": maximum if present_count else None,
            "null_count": row_count - present_count,
        }, [NODE_COLOR_VALUE_ARRAY, "float32", row_count]
    finally:
        output.close()


def _rewrite(
    source: StreamedArtifact,
    projection: NetworkGraphProjection,
    directory: Path,
    *,
    labels: bool,
    color_header: dict[str, Any] | None,
    color_spec: list[Any] | None,
) -> StreamedArtifact:
    with source.path.open("rb") as input_file:
        magic = input_file.read(len(NETWORK_GRAPH_BINARY_MAGIC))
        header_size = struct.unpack("<I", input_file.read(4))[0]
        header = json.loads(input_file.read(header_size))
        header_payload_start = len(NETWORK_GRAPH_BINARY_MAGIC) + 4 + header_size
        header_payload_start += (-header_payload_start) % 4
        if labels:
            header["node_id_encoding"] = "json"
            header["arrays"] = [item for item in header["arrays"] if item[0] != "node_uuid"]
            header["node_ids"] = "__stream__"
            header["node_labels"] = "__stream__"
        if color_spec is not None:
            header["arrays"].append(color_spec)
            header["color_property"] = color_header
        raw_fields: dict[str, Path] = {}
        if labels:
            raw_fields = {
                "node_ids": directory / "node_ids",
                "node_labels": directory / "node_labels",
            }
            header.pop("node_ids", None)
            header.pop("node_labels", None)
        base_header = json.dumps(header, separators=(",", ":")).encode()
        header_size = len(base_header)
        if raw_fields:
            header_size = len(base_header) - 1
            for name, path in raw_fields.items():
                header_size += 1 + len(json.dumps(name).encode()) + 1 + path.stat().st_size
            header_size += 1
        output_path = directory / "artifact"
        digest = hashlib.sha256()
        with output_path.open("wb") as output:

            def write(data: bytes) -> None:
                output.write(data)
                digest.update(data)

            write(magic)
            write(struct.pack("<I", header_size))
            if raw_fields:
                write(base_header[:-1])
                for name, path in raw_fields.items():
                    write(b"," + json.dumps(name).encode() + b":")
                    with path.open("rb") as raw:
                        for chunk in iter(lambda: raw.read(64 * 1024), b""):
                            write(chunk)
                write(b"}")
            else:
                write(base_header)
            write(b" " * ((4 - output.tell() % 4) % 4))
            input_file.seek(header_payload_start)
            if labels:
                input_file.seek(16 * int(source.artifact["node_count"]), 1)
            for chunk in iter(lambda: input_file.read(64 * 1024), b""):
                write(chunk)
            if color_spec is not None:
                write(b"\0" * ((4 - output.tell() % 4) % 4))
                with (directory / "node_color").open("rb") as color:
                    for chunk in iter(lambda: color.read(64 * 1024), b""):
                        write(chunk)
    artifact = {**source.artifact, "blob_key": _artifact_key(projection, digest.hexdigest())}
    artifact.update({"byte_size": output_path.stat().st_size, "sha256": digest.hexdigest()})
    if labels:
        artifact.update({"include_labels": True, "node_id_encoding": "json"})
    if color_header is not None:
        artifact["color_property_key"] = color_header["key"]
    return StreamedArtifact(str(directory), output_path, artifact)


def build_network_graph_binary_artifact_variant_stream(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    include_labels: bool,
    color_property: str | None,
    progress_callback: Callable[..., None] | None = None,
) -> StreamedArtifact:
    """Build optional full-artifact channels without graph-sized Python lists."""
    source = build_network_graph_binary_artifact_stream(
        session, projection=projection, progress_callback=progress_callback
    )
    directory = Path(tempfile.mkdtemp(prefix="lodge-network-variant-"))
    try:
        if include_labels:
            _write_labels(session, projection, directory, progress_callback)
        color_header = color_spec = None
        if color_property is not None:
            color_header, color_spec = _write_color(
                session, projection, color_property, directory, progress_callback
            )
        result = _rewrite(
            source,
            projection,
            directory,
            labels=include_labels,
            color_header=color_header,
            color_spec=color_spec,
        )
        source.cleanup()
        return result
    except BaseException:
        source.cleanup()
        shutil.rmtree(directory, ignore_errors=True)
        raise


__all__ = ["build_network_graph_binary_artifact_variant_stream"]
