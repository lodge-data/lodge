"""Pack declared graph color properties without losing missing or overflow values.

Numeric absence is NaN; categorical absence is code zero. The property type
comes from the ontology declaration, never from the current viewport's values.
"""

from __future__ import annotations

import hashlib
import math
import struct
import uuid
from dataclasses import dataclass
from typing import Any, Sequence

from sqlmodel import Session

from backend.core.network.projections.binary.color_queries import (
    _declared_entity_type_properties_sql,
    _node_property_values_sql,
)
from backend.core.network.projections.binary.constants import COLOR_PROPERTY_HEADER_KEY
from backend.core.network.projections.binary.packing import (
    _array_bytes,
    _unsigned_array_payload,
)
from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_TYPE_GEOMETRY,
    PROPERTY_TYPE_JSON,
    PROPERTY_TYPE_NUMBER,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
)

COLOR_PROPERTY_KIND_CATEGORICAL = "categorical"
COLOR_PROPERTY_KIND_NUMERIC = "numeric"

# The categorical array, and the numeric one. Exactly one of them is ever in an
# artifact, because a property has exactly one declared kind.
NODE_COLOR_CODE_ARRAY = "node_color_code"
NODE_COLOR_VALUE_ARRAY = "node_color_value"

# Distinct values the header names individually; past this the tail keeps a
# colour through hashed overflow buckets rather than a legend row.
#
# The one option ruled out is truncating the dictionary and coding the tail as
# "no value": that would draw a hundred distinct cities as "no city", which is
# not a partial answer but a false one.
#
# 64 rather than 15 (the palette length) because a legend that lists twelve rows
# and a "+21 more" tail is still a key an analyst can read against a map, and
# real geography lands there: a national facility footprint has a few dozen
# states.
#
# Far above the ceiling the NAMED key stops being readable, but the colouring
# itself does not have to stop: values beyond the top slots hash into a fixed
# set of overflow buckets, so an 8,000-value property still paints groups the
# eye can follow (same value = same colour, deterministically) while the
# legend names only the head and states how many values it is not naming.
MAX_COLOR_PROPERTY_DISTINCT_VALUES = 64

# Colour codes for values past the named dictionary: each hashes into one of
# this many buckets, offset after the named range. The client renders a bucket
# through the same wrapping palette as named codes, so buckets beyond the
# palette's length buy no extra distinctness -- what 191 buys is byte width:
# 64 named + 191 buckets tops out at code 255, so the code array provably
# never leaves uint8 and no value strings ride the header for the tail.
COLOR_PROPERTY_OVERFLOW_BUCKETS = 191


class ColorPropertyError(ValueError):
    """A named colour property that cannot be packed. Routes answer 422.

    Carries the key so a capability surface can say WHY a property is offered
    but not colourable instead of dropping it from the list -- a property
    silently missing from an ontology's own vocabulary reads as a bug.
    """

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key
        self.message = message


@dataclass(frozen=True)
class ColorPropertySpec:
    """A declared property and the encoding its declared type implies."""

    key: str
    kind: str


@dataclass(frozen=True)
class PackedColorProperty:
    """One artifact's colour block: the header entry and the array behind it."""

    header: dict[str, Any]
    array_spec: list[Any]
    payload: tuple[str, bytes]


@dataclass(frozen=True)
class ColorPropertyOption:
    """One row of the colour dropdown's vocabulary.

    A refused property is REPORTED, not dropped: a property that an operator
    can see everywhere else in the ontology and cannot find in this list reads
    as a bug in the pane, and they retry instead of choosing something else.
    ``reason`` is the same sentence the route would 422 with, so the two
    surfaces cannot describe one refusal two ways.
    """

    key: str
    label: str
    kind: str
    colorable: bool
    reason: str | None
    # Discovery does not scan values; the rendered artifact owns its legend.
    distinct_count: int | None


def color_property_options(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> list[ColorPropertyOption]:
    """Resolve color eligibility from declarations without scanning graph values.

    The packer computes the selected property's legend from rendered rows.
    Categorical cardinality never changes eligibility: overflow values retain
    deterministic colors. The optional count stays unknown at discovery time.
    """
    declared = _declared_property_types(session, projection=projection)

    options: list[ColorPropertyOption] = []
    for name in sorted(declared):
        label = name.replace("_", " ")
        try:
            spec = _spec_for_declared_types(name, declared[name])
        except ColorPropertyError as exc:
            options.append(
                ColorPropertyOption(
                    key=name,
                    label=label,
                    # No single declared kind survived, so the pane is told the
                    # one thing that is true of every refused property: it is
                    # not a ramp. The reason carries the rest.
                    kind=COLOR_PROPERTY_KIND_CATEGORICAL,
                    colorable=False,
                    reason=exc.message,
                    distinct_count=None,
                )
            )
            continue
        options.append(
            ColorPropertyOption(
                key=name,
                label=label,
                kind=spec.kind,
                colorable=True,
                reason=None,
                distinct_count=None,
            )
        )
    return options


def _declared_property_types(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> dict[str, set[str]]:
    """Every declared property name in this project, with the types declaring it."""

    declared: dict[str, set[str]] = {}
    for row in session.execute(
        _declared_entity_type_properties_sql(),
        {
            "project_id": projection.project_id,
            "tenant_id": projection.tenant_id,
            "project_branch_id": projection.project_branch_id,
        },
    ).all():
        for entry in row.properties or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            declared.setdefault(name, set()).add(str(entry.get("type") or "").strip())
    # Union the project's CANONICAL vocabulary: mapping-written properties
    # (including time-series latest values) are declared there by the
    # materializer without ever appearing as inline type entries, and the
    # colour offer must agree with the facets/filter surface about which
    # properties exist. Inline entries win on type when both declare a name.
    for name, definition in property_definitions_for_project(
        session,
        tenant_id=projection.tenant_id,
        project_id=projection.project_id,
    ).items():
        if name not in declared:
            declared[name] = {str(definition.value_type or "").strip()}
    return declared


def resolve_color_property(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    key: str,
) -> ColorPropertySpec:
    """The declared kind of ``key``, or a refusal the route turns into a 422.

    An undeclared property is refused rather than packed as an empty column.
    Silently returning "every node has no value" for a typo'd key produces a
    map that is uniformly grey and says nothing about why, which costs an
    operator far more than an error message does.

    The rules themselves are in ``_spec_for_declared_types``, which is pure, so
    a caller that already holds the declared vocabulary decides without asking
    the registry again.
    """

    name = (key or "").strip()
    if not name:
        raise ColorPropertyError(key, "a colour property name is required")
    declared = _declared_property_types(session, projection=projection)
    return _spec_for_declared_types(name, declared.get(name, set()))


def _spec_for_declared_types(name: str, declared_types: set[str]) -> ColorPropertySpec:
    """Decide one property's encoding from the types that declare it.

    A key declared with conflicting types on two entity types is refused.
    Picking one would colour half the nodes on a ramp and code the other half
    into a dictionary that does not describe them.
    """

    if not declared_types:
        raise ColorPropertyError(
            name,
            f"no entity type in this project declares a property named '{name}'",
        )
    kinds = {_kind_for_declared_type(name, declared) for declared in declared_types}
    if len(kinds) > 1:
        raise ColorPropertyError(
            name,
            (
                f"'{name}' is declared with conflicting types "
                f"({', '.join(sorted(declared_types))}), so it has no single colour encoding"
            ),
        )
    return ColorPropertySpec(key=name, kind=kinds.pop())


def _kind_for_declared_type(key: str, declared_type: str) -> str:
    """Map one declared property type onto an encoding.

    ``number`` is the only magnitude in the vocabulary. Everything else -- text,
    enum, url, boolean, date -- is a value table; a date used as a colouring is
    a table of dates, never a ramp inventing an ordering the palette cannot
    show.

    ``geometry`` and ``json`` are refused outright: a WKT polygon or a route
    plan object is neither a legend row nor a ramp position.
    """

    if declared_type == PROPERTY_TYPE_NUMBER:
        return COLOR_PROPERTY_KIND_NUMERIC
    if declared_type in (PROPERTY_TYPE_GEOMETRY, PROPERTY_TYPE_JSON):
        raise ColorPropertyError(
            key,
            f"'{key}' is a {declared_type} property, which has no colour encoding",
        )
    return COLOR_PROPERTY_KIND_CATEGORICAL


def pack_color_property(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    key: str,
    entity_ids: Sequence[uuid.UUID],
) -> PackedColorProperty:
    """Resolve ``key`` and encode it over ``entity_ids``, in that order.

    ``entity_ids`` is the artifact's own node order, so index i of the returned
    array is node i. Everything the header states -- the dictionary, the counts,
    the ramp domain, the null count -- is computed over exactly these nodes and
    no others: a domain borrowed from the whole projection would put a viewport
    of mid-sized plants at the bottom of a national ramp and read as idle.
    """

    spec = resolve_color_property(session, projection=projection, key=key)
    values_by_entity = _node_property_values(
        session,
        projection=projection,
        key=spec.key,
        entity_ids=entity_ids,
    )
    if spec.kind == COLOR_PROPERTY_KIND_NUMERIC:
        return _pack_numeric(spec, entity_ids, values_by_entity)
    return _pack_categorical(spec, entity_ids, values_by_entity)


def color_property_for_rows(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    key: str | None,
    node_rows: Sequence[Any],
) -> PackedColorProperty | None:
    """What every builder calls: ``None`` in, ``None`` out, and no query run.

    The early return is the whole default path. A builder that was not asked for
    a property does not read the type registry, does not touch the sidecar and
    emits nothing, so its artifact is identical to the one it packed before this
    module existed.
    """

    if key is None:
        return None
    return pack_color_property(
        session,
        projection=projection,
        key=key,
        entity_ids=[row.entity_id for row in node_rows],
    )


def _node_property_values(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    key: str,
    entity_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, tuple[str | None, float | None]]:
    if not entity_ids:
        return {}
    params: dict[str, Any] = {
        "property_name": key,
        "projection_id": projection.id,
        "project_id": projection.project_id,
        "tenant_id": projection.tenant_id,
        "project_branch_id": projection.project_branch_id,
    }
    # The full artifact packs every node in the projection, and a window packs
    # a subset, so a request holding as many ids as the projection has nodes IS
    # the full set and can be described by the join instead of by the ids. Read
    # conservatively: if the row's count is stale HIGH the bounded read runs
    # and is merely large, and if it is stale LOW the join returns values for
    # nodes this artifact does not pack, which are looked up by nobody.
    if len(entity_ids) >= projection.node_count:
        statement = _node_property_values_sql(bounded=False)
    else:
        statement = _node_property_values_sql(bounded=True)
        params["entity_ids"] = list(entity_ids)
    rows = session.execute(statement, params).all()
    return {
        row.entity_id: (
            str(row.value_text) if row.value_text is not None else None,
            float(row.value_number) if row.value_number is not None else None,
        )
        for row in rows
    }


def _pack_categorical(
    spec: ColorPropertySpec,
    entity_ids: Sequence[uuid.UUID],
    values_by_entity: dict[uuid.UUID, tuple[str | None, float | None]],
) -> PackedColorProperty:
    counts: dict[str, int] = {}
    for entity_id in entity_ids:
        value = values_by_entity.get(entity_id, (None, None))[0]
        if value is None:
            continue
        counts[value] = counts.get(value, 0) + 1
    # Most common first, ties broken alphabetically. Frequency order puts the
    # values an operator will actually look up at the top of a legend that shows
    # only its first rows, and the alphabetical tiebreak makes the dictionary a
    # pure function of the packed rows -- so the same window packs the same
    # bytes and the artifact's hash stays a hash of its content.
    ordered = sorted(counts, key=lambda value: (-counts[value], value))
    dictionary = ordered[:MAX_COLOR_PROPERTY_DISTINCT_VALUES]
    overflow_values = ordered[MAX_COLOR_PROPERTY_DISTINCT_VALUES:]
    code_by_value = {value: index + 1 for index, value in enumerate(dictionary)}
    # Values past the named dictionary keep colouring: each hashes into a
    # bucket code after the named range, deterministically, so a tail value
    # keeps a stable colour across windows (a value that crosses the head/tail
    # boundary between windows can shift, as head colours always have -- the
    # dictionary is frequency-ranked per window) and the header ships no
    # strings for the tail. Two tail values can share a bucket; that trades a rare collision
    # for an artifact that stays kilobytes instead of carrying an 8,000-entry
    # dictionary nobody can read as a key.
    if overflow_values:
        base = MAX_COLOR_PROPERTY_DISTINCT_VALUES + 1
        for value in overflow_values:
            digest = hashlib.sha256(value.encode("utf-8")).digest()
            bucket = int.from_bytes(digest[:4], "big") % COLOR_PROPERTY_OVERFLOW_BUCKETS
            code_by_value[value] = base + bucket
    # Code 0 is "no value", so the dictionary starts at 1 and the array's width
    # is the width the code range needs, never one bit more.
    codes: list[int] = []
    for entity_id in entity_ids:
        value = values_by_entity.get(entity_id, (None, None))[0]
        codes.append(0 if value is None else code_by_value[value])
    null_count = sum(1 for code in codes if code == 0)
    array_type, data = _unsigned_array_payload(codes)
    return PackedColorProperty(
        header={
            "key": spec.key,
            "kind": COLOR_PROPERTY_KIND_CATEGORICAL,
            "values": dictionary,
            "counts": [counts[value] for value in dictionary],
            "null_count": null_count,
            **(
                {
                    "overflow_value_count": len(overflow_values),
                    "overflow_bucket_count": COLOR_PROPERTY_OVERFLOW_BUCKETS,
                }
                if overflow_values
                else {}
            ),
        },
        array_spec=[NODE_COLOR_CODE_ARRAY, array_type, len(codes)],
        payload=(array_type, data),
    )


def _pack_numeric(
    spec: ColorPropertySpec,
    entity_ids: Sequence[uuid.UUID],
    values_by_entity: dict[uuid.UUID, tuple[str | None, float | None]],
) -> PackedColorProperty:
    values: list[float] = []
    for entity_id in entity_ids:
        number = values_by_entity.get(entity_id, (None, None))[1]
        # A parked value (the sidecar could not read a number out of what the
        # document said) and a value the type simply does not carry are the same
        # thing to a ramp: unknown. Both are NaN, which the client draws in the
        # no-value colour rather than at either end of the scale.
        if number is None or not math.isfinite(number):
            values.append(math.nan)
            continue
        # Rounded to float32 BEFORE the domain is taken, so the min and max the
        # header states are exactly the extremes of the array the client reads.
        # A float64 domain would leave the smallest packed value fractionally
        # below its own minimum and clamp at the bottom of the ramp.
        values.append(struct.unpack("<f", struct.pack("<f", number))[0])
    present = [value for value in values if not math.isnan(value)]
    return PackedColorProperty(
        header={
            "key": spec.key,
            "kind": COLOR_PROPERTY_KIND_NUMERIC,
            # Null on both when nothing in this window carries the property.
            # That is a legitimate window and the client says so; a fabricated
            # 0-to-0 domain would claim every node sits at the bottom of a ramp.
            "min": min(present) if present else None,
            "max": max(present) if present else None,
            "null_count": len(values) - len(present),
        },
        array_spec=[NODE_COLOR_VALUE_ARRAY, "float32", len(values)],
        payload=("float32", _array_bytes("f", values)),
    )


__all__ = [
    "COLOR_PROPERTY_HEADER_KEY",
    "COLOR_PROPERTY_KIND_CATEGORICAL",
    "COLOR_PROPERTY_KIND_NUMERIC",
    "MAX_COLOR_PROPERTY_DISTINCT_VALUES",
    "NODE_COLOR_CODE_ARRAY",
    "NODE_COLOR_VALUE_ARRAY",
    "ColorPropertyError",
    "ColorPropertyOption",
    "ColorPropertySpec",
    "color_property_options",
    "PackedColorProperty",
    "color_property_for_rows",
    "pack_color_property",
    "resolve_color_property",
]
