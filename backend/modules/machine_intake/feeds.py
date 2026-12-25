"""A stream spec as the shared observation feed the ontology already ingests.

Nothing here writes entities, time series or lifecycle state. A stream becomes a
``PositionalFeed``: a DataTable with one typed column per field, and the mapping
and mapping-owned bindings that table starts with. The pipeline's mapping step
applies that mapping; once it exists it is operator-owned and later windows do
not rewrite it from this spec.
"""

from __future__ import annotations

import uuid
from typing import Any, Sequence

import pandas as pd

from backend.modules.machine_intake.config import FieldSpec, IntakeMapping, StreamSpec
from backend.modules.ontology.observations.identity_claims import entity_unique_claims
from backend.modules.ontology.observations.positional import PositionalFeed

SOURCE_PREFIX = "machine-telemetry"
#: Columns every stream table carries before its mapped fields.
BASE_COLUMNS = ("entity_key", "entity_name", "observed_at", "received_at", "source_message_key")
_FIX_KEY = ("entity_key", "source_message_key")


def feed_source(connector_id: uuid.UUID, stream_name: str) -> str:
    return f"{SOURCE_PREFIX}:{connector_id}:{stream_name}"


def feed_for(
    connector_id: uuid.UUID, connector_name: str, mapping: IntakeMapping, stream: StreamSpec
) -> PositionalFeed:
    return PositionalFeed(
        entity_type=stream.entity_type,
        entity_display_name=stream.display_name,
        entity_description=stream.description
        or f"{stream.display_name} reported by plant systems.",
        table_display_name=f"{connector_name}: {stream.display_name} readings",
        source=feed_source(connector_id, stream.name),
        physical_name_hint=f"machine_intake_{stream.name}",
        fix_key=_FIX_KEY,
        identity_column="entity_key",
        name_column="entity_name",
        time_series=tuple(_time_series(spec) for spec in stream.fields),
        properties=tuple({"name": spec.column, "type": spec.type} for spec in stream.fields),
        mapping_title=f"{stream.display_name} mapping ({connector_name})",
        icon=stream.icon,
        color=stream.color,
        operational_config=_operational_config(stream),
        projection_trigger_kind="machine_intake_feed",
        evidence_columns=(
            {"name": "entity_name", "type": "string"},
            {"name": "received_at", "type": "datetime"},
            {"name": "source_message_key", "type": "string"},
        ),
        observation_bindings=_bindings(mapping, stream),
        identity_resolution=entity_unique_claims(
            identity_namespace(stream.entity_type), "entity_key"
        ),
    )


def identity_namespace(entity_type: str) -> str:
    """Where a stream's ``entity_key`` lives as an identifier. A table derived from
    the stream (a transform's output) claims the same key to join its rows onto
    the stream's entities instead of minting new ones."""

    return f"{SOURCE_PREFIX.replace('-', '_')}_{entity_type}"


def _time_series(spec: FieldSpec) -> dict[str, Any]:
    return {
        "property": spec.column,
        "timestamp_column": "observed_at",
        "value_column": spec.column,
        "value_type": spec.type,
        "shadow": spec.shadow,
    }


def _operational_config(stream: StreamSpec) -> dict[str, Any] | None:
    state = stream.state
    if state is None:
        return None
    return {
        "enabled": True,
        "initial_state": state.initial,
        "states": [
            {
                "name": item.name,
                "display_name": item.display_name or item.name.replace("_", " ").title(),
                "color": item.color,
                "terminal": item.terminal,
            }
            for item in state.states
        ],
    }


def _bindings(mapping: IntakeMapping, stream: StreamSpec) -> dict[str, Any] | None:
    bindings: dict[str, Any] = {}
    if stream.state is not None:
        bindings["state"] = _state_binding(stream)
    if stream.relationships:
        types = {item.name: item.entity_type for item in mapping.streams}
        bindings["relationships"] = [
            {
                "relationship_type": rel.relationship_type,
                "column": rel.field,
                "target_entity_types": list(
                    dict.fromkeys(
                        types[name] for name in (rel.target_stream, *rel.fallback_streams)
                    )
                ),
                **({"display_name": rel.display_name} if rel.display_name else {}),
            }
            for rel in stream.relationships
        ]
    return bindings or None


def _state_binding(stream: StreamSpec) -> dict[str, Any]:
    state = stream.state
    assert state is not None
    return {
        "value_column": state.field,
        "observed_at_column": "observed_at",
        "value_to_state": dict(state.map),
        "context_columns": list(state.context_fields),
        "unmapped_values": "ignore",
    }


def frame_for(stream: StreamSpec, rows: Sequence[dict[str, Any]]) -> pd.DataFrame:
    """Typed rows for one stream. Types are fixed up front so an all-empty first
    batch cannot give a column the wrong type for every later batch."""

    columns = [*BASE_COLUMNS, *(spec.column for spec in stream.fields)]
    frame = pd.DataFrame(list(rows), columns=columns)
    frame["received_at"] = pd.to_datetime(frame["received_at"], utc=True)
    for spec in stream.fields:
        if spec.type == "number":
            frame[spec.column] = pd.to_numeric(frame[spec.column], errors="coerce").astype(
                "float64"
            )
        elif spec.type == "boolean":
            frame[spec.column] = frame[spec.column].astype("boolean")
        else:
            frame[spec.column] = frame[spec.column].astype("object")
    return frame.drop_duplicates(subset=list(_FIX_KEY), keep="last").reset_index(drop=True)


__all__ = [
    "BASE_COLUMNS",
    "SOURCE_PREFIX",
    "feed_for",
    "feed_source",
    "frame_for",
    "identity_namespace",
]
