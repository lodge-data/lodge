"""Entity valid-time end to end: binding -> columns -> packed graph -> zones."""

from __future__ import annotations

import json
import math
import struct
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.builders_full import (
    build_network_graph_binary_artifact,
)
from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_MAGIC
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.crud import (
    create_type_definition,
    update_type_definition,
)
from backend.modules.ontology.entity_types.validation import InvalidPropertyError
from backend.modules.ontology.property_values.service import (
    sync_entity_property_values,
    sync_property_values_for_entity_ids,
)

pytestmark = pytest.mark.integration

_ONSET = datetime(2026, 9, 16, 12, tzinfo=timezone.utc)
_EXPIRES = datetime(2026, 9, 17, tzinfo=timezone.utc)


def _alert_type(db_session: Session, project: Project, binding: dict[str, Any]):
    return create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="weather_alert",
        display_name="Weather alert",
        properties=[
            {"name": "onset", "type": "date", "temporal": False},
            {"name": "expires", "type": "date", "temporal": False},
            {"name": "headline", "type": "string", "temporal": False},
        ],
        time_binding=binding,
    )


def _alert(db_session: Session, project: Project, name: str, **props: Any) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="weather_alert",
        canonical_name=name,
        properties=dict(props),
    )
    db_session.add(entity)
    db_session.commit()
    sync_entity_property_values(db_session, entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity


def test_the_window_lands_on_the_entity_at_sync_and_follows_the_binding(
    db_session: Session, project: Project
) -> None:
    definition = _alert_type(
        db_session,
        project,
        {"valid_from_property": "onset", "valid_to_property": "expires"},
    )
    db_session.commit()
    alert = _alert(
        db_session,
        project,
        "Flood warning",
        onset="2026-09-16T12:00:00Z",
        expires="2026-09-17T00:00:00Z",
    )
    assert (alert.valid_from, alert.valid_to) == (_ONSET, _EXPIRES)
    open_ended = _alert(db_session, project, "Heat advisory", onset="2026-09-16T12:00:00Z")
    assert (open_ended.valid_from, open_ended.valid_to) == (_ONSET, None)
    junk = _alert(db_session, project, "Odd one", onset="soon", expires=12)
    assert (junk.valid_from, junk.valid_to) == (None, None)

    # The bulk path (what materialization runs) derives the same window.
    alert.properties = {**alert.properties, "expires": "2026-09-18T00:00:00Z"}
    db_session.add(alert)
    db_session.commit()
    sync_property_values_for_entity_ids(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_ids=[alert.id]
    )
    db_session.commit()
    db_session.refresh(alert)
    assert alert.valid_to == datetime(2026, 9, 18, tzinfo=timezone.utc)

    # Rebinding to one side re-derives every entity of the type; clearing
    # makes them timeless again, in the same transaction.
    update_type_definition(
        db_session, type_id=definition.id, time_binding={"valid_to_property": "expires"}
    )
    db_session.commit()
    db_session.refresh(alert)
    db_session.refresh(open_ended)
    assert (alert.valid_from, alert.valid_to) == (
        None,
        datetime(2026, 9, 18, tzinfo=timezone.utc),
    )
    assert (open_ended.valid_from, open_ended.valid_to) == (None, None)
    update_type_definition(db_session, type_id=definition.id, clear_fields={"time_binding"})
    db_session.commit()
    db_session.refresh(alert)
    assert (alert.valid_from, alert.valid_to) == (None, None)

    # A properties PATCH that drops a bound date property is refused.
    update_type_definition(
        db_session, type_id=definition.id, time_binding={"valid_from_property": "onset"}
    )
    with pytest.raises(InvalidPropertyError, match="not a declared property"):
        update_type_definition(
            db_session,
            type_id=definition.id,
            properties=[{"name": "headline", "type": "string", "temporal": False}],
        )


_SIZES = {
    "float32": 4,
    "float64": 8,
    "uint32": 4,
    "int32": 4,
    "uint16": 2,
    "int16": 2,
    "uint8": 1,
    "int8": 1,
}


def _decode(payload: bytes) -> tuple[dict[str, Any], dict[str, list[float]]]:
    """A separate reader, like the elevation test's: the float64 arrays only."""

    header_start = len(NETWORK_GRAPH_BINARY_MAGIC)
    (header_length,) = struct.unpack("<I", payload[header_start : header_start + 4])
    body_start = header_start + 4 + header_length
    header = json.loads(payload[header_start + 4 : body_start])
    body_start += (4 - (body_start % 4)) % 4
    arrays: dict[str, list[float]] = {}
    offset = body_start
    for name, array_type, count in header["arrays"]:
        width = _SIZES[array_type]
        if array_type != "uint8":
            offset += (4 - (offset % 4)) % 4
        if array_type == "float64":
            raw = payload[offset : offset + width * count]
            arrays[name] = list(struct.unpack(f"<{count}d", raw))
        offset += width * count
    return header, arrays


def test_the_packed_graph_carries_each_node_window_with_nan_for_unbounded(
    db_session: Session, project: Project
) -> None:
    _alert_type(
        db_session, project, {"valid_from_property": "onset", "valid_to_property": "expires"}
    )
    db_session.commit()
    timed = _alert(
        db_session,
        project,
        "Flood warning",
        onset="2026-09-16T12:00:00Z",
        expires="2026-09-17T00:00:00Z",
    )
    timeless = _alert(db_session, project, "Standing notice")
    projection = materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    payload, _metadata = build_network_graph_binary_artifact(db_session, projection=projection)
    header, arrays = _decode(payload)
    names = [name for name, _type, _count in header["arrays"]]
    assert header["format"].endswith(".v10")
    assert names.index("node_valid_from") + 1 == names.index("node_valid_to")
    assert names.index("node_valid_to") < names.index("edge_source_index")
    by_id = dict(zip(header["node_ids"], zip(arrays["node_valid_from"], arrays["node_valid_to"])))
    assert by_id[str(timed.id)] == (_ONSET.timestamp(), _EXPIRES.timestamp())
    assert all(math.isnan(value) for value in by_id[str(timeless.id)])


def test_a_population_above_the_cap_is_refused_before_the_walk(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.modules.ontology.entity_types import time_binding as module

    definition = _alert_type(db_session, project, {})
    db_session.commit()
    _alert(db_session, project, "One", onset="2026-09-16T12:00:00Z")
    _alert(db_session, project, "Two", onset="2026-09-16T12:00:00Z")
    monkeypatch.setattr(module, "ENTITY_CAP", 1)
    with pytest.raises(module.EntityCountTooLargeError, match="above the 1 cap"):
        update_type_definition(
            db_session,
            type_id=definition.id,
            time_binding={"valid_from_property": "onset"},
        )


def test_a_renamed_date_property_carries_the_binding_with_it(
    db_session: Session, project: Project
) -> None:
    from backend.modules.ontology.entity_types.time_binding import (
        rename_time_binding_property,
    )

    assert rename_time_binding_property(
        {"valid_from_property": "onset", "valid_to_property": "expires"},
        old_property="onset",
        new_property="begins_at",
    ) == {"valid_from_property": "begins_at", "valid_to_property": "expires"}
    # Untouched bindings report no change, so the caller's transition is a
    # no-op rather than a rewrite of the same values.
    assert (
        rename_time_binding_property(
            {"valid_to_property": "expires"},
            old_property="onset",
            new_property="begins_at",
        )
        is None
    )
    assert rename_time_binding_property({}, old_property="a", new_property="b") is None
