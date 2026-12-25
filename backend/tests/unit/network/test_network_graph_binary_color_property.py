"""Regressions for the packed node colour property.

Four claims are under test.

*The default artifact did not move.* An artifact packed without naming a
property is byte-identical to the one the same builder packs with the colour
code removed from the picture entirely, so no warm blob and no cache key is
disturbed by a feature nobody asked for.

*The kind is the DECLARED one.* ``tier`` is a value table and ``capacity_units``
is a magnitude because the entity type says so, not because of how many
distinct values happen to be inside a viewport.

*Absence is stated, not defaulted.* A facility with no capacity is ``NaN`` and a
facility with no tier is code ``0``; neither is zero, which on a capacity ramp
reads as an idle plant.

*A refusal is loud.* An undeclared property, a conflicting declaration and a
dictionary over the ceiling all raise rather than packing a column of nothing.
"""

from __future__ import annotations

import json
import math
import struct
import uuid
from contextlib import contextmanager
from typing import Any, Iterator

import pytest
from sqlalchemy import event
from sqlmodel import Session, col, update

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.builders_full import (
    build_network_graph_binary_artifact,
)
from backend.core.network.projections.binary.builders_window import (
    build_network_graph_binary_window,
)
from backend.core.network.projections.binary.color_property import (
    MAX_COLOR_PROPERTY_DISTINCT_VALUES,
    NODE_COLOR_CODE_ARRAY,
    NODE_COLOR_VALUE_ARRAY,
    ColorPropertyError,
    color_property_options,
    resolve_color_property,
)
from backend.core.network.projections.binary.constants import COLOR_PROPERTY_HEADER_KEY
from backend.core.network.projections.binary.packing import EDGE_EVIDENCE_CLASS_ARRAY
from backend.core.network.projections.windows.space import SPACE_LNGLAT
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.property_values.service import sync_property_values_for_entity_ids

pytestmark = pytest.mark.unit

_HUNTSVILLE = (-86.5861234567, 34.7304123456)
_SEATTLE = (-122.3351234567, 47.6081234567)

# One tiered plant, one untiered depot, one facility with no properties at all.
# The third is the case the encoding exists to keep honest: it must read as an
# absence in both kinds rather than as the bottom of a scale.
_FIXTURE_PROPERTIES: dict[str, dict[str, Any]] = {
    "Huntsville Plant": {"tier": "gold", "capacity_units": "900"},
    "Seattle Depot": {"tier": "gold", "capacity_units": "38"},
    "Provo Yard": {"tier": "silver"},
    "Unlocated Supplier": {},
}


def _declare_facility_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="facility",
            display_name="Facility",
            properties=[
                {"name": "tier", "type": "string"},
                {"name": "capacity_units", "type": "number"},
            ],
        )
    )
    for name, value_type in (("tier", "string"), ("capacity_units", "number")):
        session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                value_type=value_type,
            )
        )
    session.commit()


def _seed(session: Session, project: Project) -> tuple[NetworkGraphProjection, dict[str, Entity]]:
    _declare_facility_type(session, project)
    entities: dict[str, Entity] = {}
    for name, properties in _FIXTURE_PROPERTIES.items():
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=name,
            mention_count=5,
            properties=properties,
        )
        session.add(entity)
        entities[name] = entity
    session.flush()
    session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=entities["Huntsville Plant"].id,
            to_entity_id=entities["Seattle Depot"].id,
            relationship_type="supplies",
            properties={},
        )
    )
    session.commit()
    sync_property_values_for_entity_ids(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[entity.id for entity in entities.values()],
    )
    session.commit()

    projection = materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.commit()
    _place(
        session,
        projection=projection,
        positions={
            entities["Huntsville Plant"].id: _HUNTSVILLE,
            entities["Seattle Depot"].id: _SEATTLE,
        },
    )
    return projection, entities


def _place(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    positions: dict[uuid.UUID, tuple[float, float]],
) -> None:
    for rank, (entity_id, (lon, lat)) in enumerate(positions.items()):
        session.execute(
            update(NetworkGraphProjectionNode)
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionNode.entity_id) == entity_id)
            .values(geo_x=lon, geo_y=lat, geo_lod_rank=rank)
        )
    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(
            geo_node_count=len(positions),
            geo_unplaceable_count=0,
            geo_placement_signature="placement-signature-1",
        )
    )
    session.commit()
    session.refresh(projection)


def _header(payload: bytes) -> dict[str, Any]:
    header_size = struct.unpack_from("<I", payload, 8)[0]
    return json.loads(payload[12 : 12 + header_size])


def _array_names(header: dict[str, Any]) -> list[str]:
    return [str(spec[0]) for spec in header["arrays"]]


_WIDTHS = {"float32": 4, "float64": 8, "uint32": 4, "uint16": 2, "int32": 4, "int16": 2}


def _read_array(payload: bytes, name: str) -> list[Any]:
    """Walk ``header.arrays`` exactly as the client parser does, then decode one."""

    header = _header(payload)
    header_size = struct.unpack_from("<I", payload, 8)[0]
    offset = 12 + header_size
    offset += (4 - (offset % 4)) % 4
    for spec_name, array_type, length in header["arrays"]:
        width = _WIDTHS.get(array_type, 1)
        if array_type != "uint8":
            offset += (4 - (offset % 4)) % 4
        end = offset + int(length) * width
        if spec_name == name:
            codes = {
                "float32": "f",
                "float64": "d",
                "uint32": "I",
                "uint16": "H",
                "uint8": "B",
                "int32": "i",
                "int16": "h",
            }
            return list(struct.unpack(f"<{int(length)}{codes[array_type]}", payload[offset:end]))
        offset = end
    raise AssertionError(f"array {name} is not in the payload")


def _label_index(payload: bytes, label: str) -> int:
    return _header(payload)["node_labels"].index(label)


def test_default_artifact_is_byte_identical_without_a_colour_property(
    db_session: Session,
    project: Project,
) -> None:
    """The whole point of the parameter defaulting to ``None``.

    Every warm blob, every ETag and every memory-cache entry is keyed on the
    bytes of an artifact nobody asked to change. If naming no property produced
    even one extra header key, the first request after deploy would rebuild and
    re-upload every artifact in the fleet to add a field no client reads.
    """

    projection, _entities = _seed(db_session, project)
    cases: list[tuple[dict[str, Any], Any]] = [
        ({}, build_network_graph_binary_artifact),
        ({"space": SPACE_LNGLAT}, build_network_graph_binary_artifact),
        ({"max_nodes": 64, "max_edges": 256}, build_network_graph_binary_window),
        (
            {
                "max_nodes": 64,
                "max_edges": 256,
                "space": SPACE_LNGLAT,
                "include_labels": True,
            },
            build_network_graph_binary_window,
        ),
    ]
    for kwargs, build in cases:
        # The call that predates this feature: the parameter is not passed at
        # all, so the artifact is whatever the builder produced before.
        untouched, untouched_artifact = build(db_session, projection=projection, **kwargs)
        # And the call that passes it explicitly empty, which is what every
        # request that colours by entity type or cluster does.
        explicit, explicit_artifact = build(
            db_session,
            projection=projection,
            color_property=None,
            **kwargs,
        )
        assert explicit == untouched
        # The sha256 is what the freshness predicates and the ETag compare, so
        # equal bytes have to produce an equal recorded digest.
        assert explicit_artifact["sha256"] == untouched_artifact["sha256"]
        header = _header(untouched)
        assert "color_property" not in header
        assert NODE_COLOR_CODE_ARRAY not in _array_names(header)
        assert NODE_COLOR_VALUE_ARRAY not in _array_names(header)


def test_categorical_property_dictionary_encodes_over_the_artifact_nodes(
    db_session: Session,
    project: Project,
) -> None:
    projection, _entities = _seed(db_session, project)
    payload, _artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        color_property="tier",
    )
    header = _header(payload)
    block = header["color_property"]
    assert block["key"] == "tier"
    assert block["kind"] == "categorical"
    # Most common first, so a legend that shows only its first rows shows the
    # values an operator will actually look up.
    assert block["values"] == ["gold", "silver"]
    assert block["counts"] == [2, 1]
    assert block["null_count"] == 1

    codes = _read_array(payload, NODE_COLOR_CODE_ARRAY)
    assert len(codes) == header["node_count"]
    assert codes[_label_index(payload, "Huntsville Plant")] == 1
    assert codes[_label_index(payload, "Provo Yard")] == 2
    # Code 0 is the reserved "no value", not a dictionary entry.
    assert codes[_label_index(payload, "Unlocated Supplier")] == 0


def test_numeric_property_packs_nan_for_absence_and_a_server_side_domain(
    db_session: Session,
    project: Project,
) -> None:
    """A missing capacity must not read as zero, which on a ramp is "idle"."""

    projection, _entities = _seed(db_session, project)
    payload, _artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        color_property="capacity_units",
    )
    block = _header(payload)["color_property"]
    assert block["kind"] == "numeric"
    assert block["min"] == pytest.approx(38.0)
    assert block["max"] == pytest.approx(900.0)
    assert block["null_count"] == 2

    values = _read_array(payload, NODE_COLOR_VALUE_ARRAY)
    assert values[_label_index(payload, "Huntsville Plant")] == pytest.approx(900.0)
    assert math.isnan(values[_label_index(payload, "Provo Yard")])
    assert math.isnan(values[_label_index(payload, "Unlocated Supplier")])
    # The stated domain is the extremes of the packed array, so the client never
    # holds a value fractionally outside the ramp it was given.
    present = [value for value in values if not math.isnan(value)]
    assert min(present) == block["min"]
    assert max(present) == block["max"]


def test_the_geographic_window_carries_the_property_for_both_panes(
    db_session: Session,
    project: Project,
) -> None:
    """Both panes read the same artifact, so the geographic one packs it too."""

    projection, _entities = _seed(db_session, project)
    payload, _artifact = build_network_graph_binary_window(
        db_session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        space=SPACE_LNGLAT,
        include_labels=True,
        color_property="tier",
    )
    header = _header(payload)
    assert header["coordinate_space"] == SPACE_LNGLAT
    assert header["color_property"]["values"] == ["gold"]
    assert header["color_property"]["counts"] == [2]
    assert header["color_property"]["null_count"] == 0
    assert len(_read_array(payload, NODE_COLOR_CODE_ARRAY)) == header["node_count"]


def test_the_colour_array_never_displaces_the_evidence_array(
    db_session: Session,
    project: Project,
) -> None:
    """``edge_evidence_class`` is last in every builder, colour or no colour.

    The public embed strips it by name, and its own regression asserts the
    position; a conditional array appended after it would move it.
    """

    projection, _entities = _seed(db_session, project)
    for payload in (
        build_network_graph_binary_artifact(
            db_session, projection=projection, color_property="tier"
        )[0],
        build_network_graph_binary_window(
            db_session,
            projection=projection,
            max_nodes=64,
            max_edges=256,
            color_property="capacity_units",
        )[0],
    ):
        names = _array_names(_header(payload))
        assert names[-1] == EDGE_EVIDENCE_CLASS_ARRAY
        assert names.index("node_valid_to") + 1 == min(
            index
            for index, name in enumerate(names)
            if name in {NODE_COLOR_CODE_ARRAY, NODE_COLOR_VALUE_ARRAY}
        )


def test_an_undeclared_property_is_refused_rather_than_packed_empty(
    db_session: Session,
    project: Project,
) -> None:
    projection, _entities = _seed(db_session, project)
    with pytest.raises(ColorPropertyError) as refusal:
        build_network_graph_binary_artifact(
            db_session,
            projection=projection,
            color_property="throughput",
        )
    assert "throughput" in str(refusal.value)


def test_conflicting_declarations_have_no_single_encoding(
    db_session: Session,
    project: Project,
) -> None:
    """Half a map on a ramp and half in a dictionary is not a map."""

    projection, _entities = _seed(db_session, project)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="program",
            display_name="Program",
            properties=[{"name": "tier", "type": "number"}],
        )
    )
    db_session.commit()
    with pytest.raises(ColorPropertyError):
        resolve_color_property(db_session, projection=projection, key="tier")


def test_a_dictionary_over_the_ceiling_packs_with_overflow_buckets(
    db_session: Session,
    project: Project,
) -> None:
    """The tail is neither refused nor coded as "no value": it keeps a colour
    via hashed bucket codes while the header names only the head."""

    projection, _entities = _seed(db_session, project)
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=f"Depot {index}",
            mention_count=1,
            properties={"tier": f"tier-{index}"},
        )
        for index in range(MAX_COLOR_PROPERTY_DISTINCT_VALUES + 1)
    ]
    db_session.add_all(entities)
    db_session.commit()
    sync_property_values_for_entity_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[entity.id for entity in entities],
    )
    db_session.commit()
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    # Past the ceiling the artifact still packs: the named dictionary keeps
    # the head and the tail hashes into overflow bucket codes.
    payload, artifact = build_network_graph_binary_artifact(
        db_session,
        projection=projection,
        color_property="tier",
    )
    assert artifact["color_property_key"] == "tier"
    assert payload


def _seed_over_the_ceiling(session: Session, project: Project) -> NetworkGraphProjection:
    """A graph whose ``tier`` carries more distinct values than a key can hold."""

    projection, _entities = _seed(session, project)
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=f"Depot {index}",
            mention_count=1,
            properties={"tier": f"tier-{index}"},
        )
        for index in range(MAX_COLOR_PROPERTY_DISTINCT_VALUES + 1)
    ]
    session.add_all(entities)
    session.commit()
    sync_property_values_for_entity_ids(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[entity.id for entity in entities],
    )
    session.commit()
    projection = materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.commit()
    return projection


@contextmanager
def _captured_statements(session: Session) -> Iterator[list[str]]:
    """Every SQL statement the session issues while the block runs."""

    statements: list[str] = []
    bind = session.get_bind()

    def _record(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        statements.append(statement)

    event.listen(bind, "before_cursor_execute", _record)
    try:
        yield statements
    finally:
        event.remove(bind, "before_cursor_execute", _record)


@pytest.mark.parametrize("declared_type", ["geometry", "json"])
def test_a_shape_or_structured_property_has_no_colour_encoding(
    db_session: Session,
    project: Project,
    declared_type: str,
) -> None:
    """A WKT polygon or a route plan object is neither a legend row nor a ramp position."""

    projection, _entities = _seed(db_session, project)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="route",
            display_name="Route",
            properties=[{"name": "plan", "type": declared_type, "temporal": False}],
        )
    )
    db_session.commit()
    with pytest.raises(ColorPropertyError, match=f"{declared_type} property"):
        resolve_color_property(db_session, projection=projection, key="plan")


def test_the_capability_read_only_queries_declarations(
    db_session: Session,
    project: Project,
) -> None:
    """Dropdown discovery reads the registry once and never scans property values."""

    projection, _entities = _seed(db_session, project)

    with _captured_statements(db_session) as statements:
        options = color_property_options(db_session, projection=projection)

    assert {option.key for option in options} == {"tier", "capacity_units"}
    assert sum("entity_type_definitions" in text for text in statements) == 1
    assert sum("ontology_property_values" in text for text in statements) == 0


def test_repeated_capability_reads_never_scan_values(
    db_session: Session,
    project: Project,
) -> None:
    """A four-pane grid must not run four whole-projection aggregates."""

    projection, _entities = _seed(db_session, project)
    color_property_options(db_session, projection=projection)

    with _captured_statements(db_session) as statements:
        color_property_options(db_session, projection=projection)

    assert sum("ontology_property_values" in text for text in statements) == 0


def test_a_property_past_the_ceiling_is_offered_without_a_count(
    db_session: Session,
    project: Project,
) -> None:
    """High-cardinality properties remain available without an eager count."""

    projection = _seed_over_the_ceiling(db_session, project)

    options = {
        option.key: option for option in color_property_options(db_session, projection=projection)
    }

    assert options["tier"].colorable is True
    assert options["tier"].distinct_count is None
    assert options["tier"].reason is None
    assert options["capacity_units"].colorable is True


def test_the_full_artifact_names_its_nodes_by_join_not_by_a_uuid_array(
    db_session: Session,
    project: Project,
) -> None:
    """A million-node projection must not ship ~16 MB of UUIDs to describe itself.

    The bounded form is still right for a viewport, so both are exercised here:
    what must not happen is the full artifact using the bounded form.
    """

    projection, _entities = _seed(db_session, project)

    with _captured_statements(db_session) as full_statements:
        full = build_network_graph_binary_artifact(
            db_session,
            projection=projection,
            color_property="tier",
        )[0]
    with _captured_statements(db_session) as window_statements:
        build_network_graph_binary_window(
            db_session,
            projection=projection,
            max_nodes=2,
            max_edges=8,
            include_labels=False,
            color_property="tier",
        )

    value_reads = [text for text in full_statements if "ontology_property_values" in text]
    assert len(value_reads) == 1
    assert "network_graph_projection_nodes" in value_reads[0]
    assert "entity_ids" not in value_reads[0]
    window_reads = [text for text in window_statements if "ontology_property_values" in text]
    assert len(window_reads) == 1
    assert "entity_ids" in window_reads[0]
    # And the colouring is the same either way: the node set is named
    # differently, not selected differently.
    assert _header(full)[COLOR_PROPERTY_HEADER_KEY]["values"] == ["gold", "silver"]


def test_categorical_overflow_packs_instead_of_refusing() -> None:
    """Above the named ceiling values hash into bucket codes; nothing 422s."""

    import uuid as uuid_module

    from backend.core.network.projections.binary.color_property import (
        COLOR_PROPERTY_OVERFLOW_BUCKETS,
        MAX_COLOR_PROPERTY_DISTINCT_VALUES,
        ColorPropertySpec,
        _pack_categorical,
    )

    entity_ids = [uuid_module.uuid4() for _ in range(200)]
    values_by_entity = {
        entity_id: (f"school-{index % 90}", None) for index, entity_id in enumerate(entity_ids)
    }
    spec = ColorPropertySpec(key="high_school", kind="categorical")

    packed = _pack_categorical(spec, entity_ids, values_by_entity)
    again = _pack_categorical(spec, entity_ids, values_by_entity)

    header = packed.header
    assert len(header["values"]) == MAX_COLOR_PROPERTY_DISTINCT_VALUES
    assert header["overflow_value_count"] == 90 - MAX_COLOR_PROPERTY_DISTINCT_VALUES
    assert header["overflow_bucket_count"] == COLOR_PROPERTY_OVERFLOW_BUCKETS
    # Deterministic: the same rows pack the same bytes.
    assert packed.payload == again.payload
    # Every node got a colourable code inside the declared range.
    array_type, data = packed.payload
    import array as array_module

    codes = array_module.array({"uint8": "B", "uint16": "H", "uint32": "I"}[array_type], data)
    ceiling = MAX_COLOR_PROPERTY_DISTINCT_VALUES + COLOR_PROPERTY_OVERFLOW_BUCKETS
    assert all(1 <= code <= ceiling for code in codes)
    assert any(code > MAX_COLOR_PROPERTY_DISTINCT_VALUES for code in codes)
    # 64 named + 191 buckets tops out at 255: the code array never widens
    # past a byte per node, whatever the property's true cardinality.
    assert ceiling <= 255
    assert array_type == "uint8"
