"""What an entity type declares about the properties written to its entities.

One query per write batch loads, for every entity type in the batch, its
declared property definitions and which of them are temporal (including the
two coordinates of a ``lat_lon`` geo binding marked temporal). A type that is not registered on the
project has no schema, and its writes are not checked.

A property can also be time-varying in the data before the type says so: the
project already holds dated history for it on entities of the type, as native
observations or as a DataTable mapping's time series. The scalar such an
entity carries is that history's latest-value shadow, so a flat write would
replace it with a value no timeline holds. Those properties are reported in
``WriteSchema.history`` and the write path treats them as temporal. The
check covers only the property names the write carries, one indexed lookup
per name, so a project holding millions of observations pays nothing for
properties a write does not touch.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entity_type_definitions import (
    PROPERTY_TEMPORAL,
    PROPERTY_TYPE_BOOLEAN,
    PROPERTY_TYPE_DATE,
    PROPERTY_TYPE_NUMBER,
    PROPERTY_TYPE_STRING,
    PROPERTY_TYPES,
    UNDATED_PROPERTY_TYPES,
    EntityTypeDefinition,
)
from backend.modules.ontology.geo.bindings import geo_binding_from_config
from backend.modules.ontology.property_writes.values import coerce_property_value
from backend.modules.ontology.timeseries.definitions import (
    mapped_static_properties,
    mapped_timeseries_properties,
    observed_timeseries_properties,
)

_OBSERVATION_VALUE_TYPES = {
    PROPERTY_TYPE_NUMBER: "number",
    PROPERTY_TYPE_BOOLEAN: "boolean",
    PROPERTY_TYPE_DATE: "datetime",
}
_DECLARED_TYPES = {value: key for key, value in _OBSERVATION_VALUE_TYPES.items()}
# A mapping's richer column types, as the entity type library names them.
_MAPPED_TYPES = {"datetime": PROPERTY_TYPE_DATE}


@dataclass(frozen=True)
class WriteSchema:
    """One entity type's declarations, as the write path reads them."""

    entity_type: str
    #: Declared property definitions by name.
    properties: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    #: Temporal property name -> observation value type.
    temporal: Mapping[str, str] = field(default_factory=dict)
    #: Property name -> value type of the dated history the project already
    #: holds for it on entities of this type, for the names the write carries.
    history: Mapping[str, str] = field(default_factory=dict)
    #: Property name -> declared type that an active spreadsheet mapping
    #: writes as a plain value on this type; the mapping is its declaration.
    mapped: Mapping[str, str] = field(default_factory=dict)

    def time_varying(self, name: str) -> str | None:
        """The observation value type when ``name`` must be written dated."""

        return self.temporal.get(name) or self.history.get(name)

    def definition(self, name: str) -> Mapping[str, Any] | None:
        """``name``'s declared definition, else the one its history or a mapping implies."""

        declared = self.properties.get(name)
        if declared is not None:
            return declared
        if name in self.history:
            return {
                "name": name,
                "type": _DECLARED_TYPES.get(self.history[name], PROPERTY_TYPE_STRING),
            }
        if name in self.mapped:
            return mapped_definition(name, self.mapped[name])
        return None

    def coerce(self, name: str, value: Any) -> Any:
        """``value`` as stored for ``name``'s typed definition; see ``coerce_property_value``.

        The type check every write path shares. A name without a typed
        definition passes through unchanged: whether an undeclared name may be
        written at all is each path's own rule. Raises ``PropertyWriteError``.
        """

        definition = self.definition(name)
        if value is None or definition is None or "type" not in definition:
            return value
        return coerce_property_value(name, definition, value, entity_type=self.entity_type)


def mapped_definition(name: str, mapped_type: str) -> dict[str, Any]:
    """The definition a spreadsheet mapping's column type declares for ``name``.

    A column type outside the library's vocabulary has no type to check
    against, so its definition carries none.
    """

    kind = _MAPPED_TYPES.get(mapped_type, mapped_type)
    return {"name": name, "type": kind} if kind in PROPERTY_TYPES else {"name": name}


def observation_value_type(declared_type: str | None) -> str:
    return _OBSERVATION_VALUE_TYPES.get(str(declared_type), "string")


def write_schemas_by_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_types: Iterable[str],
    property_names: Iterable[str],
) -> dict[str, WriteSchema]:
    """Schemas for the registered types among ``entity_types``.

    ``property_names`` are the names the write carries; each schema's
    ``history`` covers them. Read in the checked-out branch's view: a
    branch working copy of a type wins over the Main row it replaces.
    Deprecated types are included, since their entities can still be edited.
    """

    names = sorted({name for name in entity_types if name})
    if not names:
        return {}
    statement = (
        select(
            EntityTypeDefinition.name,
            EntityTypeDefinition.properties,
            EntityTypeDefinition.geo_binding,
        )
        .where(col(EntityTypeDefinition.project_id) == project_id)
        .where(col(EntityTypeDefinition.name).in_(names))
        .where(branch_scope_clause(EntityTypeDefinition))
        .order_by(col(EntityTypeDefinition.project_branch_id).desc().nullslast())
    )
    statement = (
        statement.where(col(EntityTypeDefinition.tenant_id).is_(None))
        if tenant_id is None
        else statement.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    )
    schemas: dict[str, WriteSchema] = {}
    for name, properties, geo_binding in session.execute(statement):
        if name in schemas:
            continue
        schemas[name] = _schema(name, properties or [], geo_binding or {})
    if not schemas:
        return schemas
    written = {str(name).strip() for name in property_names if str(name).strip()}
    history = _histories(
        session, project_id=project_id, tenant_id=tenant_id, schemas=schemas, written=written
    )
    mapped = (
        mapped_static_properties(
            session, project_id=project_id, entity_types=set(schemas), tenant_id=tenant_id
        )
        if any(written - set(schema.properties) for schema in schemas.values())
        else {}
    )
    return {
        name: replace(schema, history=history.get(name, {}), mapped=mapped.get(name, {}))
        for name, schema in schemas.items()
    }


def _schema(name: str, properties: list[Any], geo_binding: Mapping[str, Any]) -> WriteSchema:
    declared = {
        prop["name"]: prop
        for prop in properties
        if isinstance(prop, dict) and isinstance(prop.get("name"), str)
    }
    temporal = {
        prop_name: observation_value_type(prop.get("type"))
        for prop_name, prop in declared.items()
        if prop.get(PROPERTY_TEMPORAL) is True and prop.get("type") not in UNDATED_PROPERTY_TYPES
    }
    binding = geo_binding_from_config(geo_binding)
    if binding is not None and binding.temporal:
        for axis in (binding.lat_property, binding.lon_property):
            if axis:
                temporal[axis] = "number"
                # Validation requires the axes to be declared numbers; this only
                # guards a stored binding that predates that rule.
                declared.setdefault(axis, {"name": axis, "type": PROPERTY_TYPE_NUMBER})
    return WriteSchema(entity_type=name, properties=declared, temporal=temporal)


def declared_timeline_names(
    properties: list[Any], geo_binding: Mapping[str, Any]
) -> frozenset[str]:
    """Properties a type definition declares time-varying, geo axes included."""

    return frozenset(_schema("", properties or [], geo_binding or {}).temporal)


def _histories(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    schemas: Mapping[str, WriteSchema],
    written: set[str],
) -> dict[str, dict[str, str]]:
    """Entity type -> {property: value type} the project already holds as history.

    Uses the timeline read path's own definition of a time-series property
    (``timeseries.definitions``): an active time-series mapping for the type,
    or a native observation on a live entity of the type. Only the written
    names are looked up.
    """

    if not written:
        return {}
    mapped = mapped_timeseries_properties(
        session, project_id=project_id, entity_types=set(schemas), tenant_id=tenant_id
    )
    found: dict[str, dict[str, str]] = {}
    for entity_type in schemas:
        observed = observed_timeseries_properties(
            session,
            project_id=project_id,
            entity_type=entity_type,
            property_names=written - set(mapped.get(entity_type, {})),
            tenant_id=tenant_id,
        )
        history = {**observed, **mapped.get(entity_type, {})}
        if history:
            found[entity_type] = history
    return found


__all__ = [
    "WriteSchema",
    "declared_timeline_names",
    "mapped_definition",
    "write_schemas_by_type",
]
