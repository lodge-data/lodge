"""Typed ontology mapping bindings for sensor-driven spatial and state updates."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, cast

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.entity_types.crud import get_type_definition_by_name
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.validation.fields import _validate_columns

OBSERVATION_BINDINGS_KEY = "observation_bindings"
_SPATIAL_REQUIRED = {
    "frame_entity_id_column",
    "x_m_column",
    "y_m_column",
    "z_m_column",
    "observed_at_column",
}
_SPATIAL_OPTIONAL = {
    "confidence_column",
    "width_m_column",
    "depth_m_column",
    "height_m_column",
    "qx_column",
    "qy_column",
    "qz_column",
    "qw_column",
}
_QUATERNION_KEYS = ("qx_column", "qy_column", "qz_column", "qw_column")
_DIMENSION_KEYS = ("width_m_column", "depth_m_column", "height_m_column")
_STATE_KEYS = {
    "value_column",
    "observed_at_column",
    "value_to_state",
    "default_state",
    "context_columns",
    "unmapped_values",
}
_RELATIONSHIP_KEYS = {"relationship_type", "column", "target_entity_types", "display_name"}
_SNAKE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
MAX_RELATIONSHIP_BINDINGS = 16
UNMAPPED_ERROR = "error"
UNMAPPED_IGNORE = "ignore"


@dataclass(frozen=True)
class SpatialObservationBinding:
    frame_entity_id_column: str
    x_m_column: str
    y_m_column: str
    z_m_column: str
    observed_at_column: str
    confidence_column: str | None = None
    dimensions_columns: tuple[str, str, str] | None = None
    quaternion_columns: tuple[str, str, str, str] | None = None


@dataclass(frozen=True)
class StateObservationBinding:
    value_column: str
    observed_at_column: str
    value_to_state: dict[str, str]
    default_state: str | None
    context_columns: tuple[str, ...]
    # "error" refuses a row whose value has no configured state; "ignore" leaves
    # the entity's state unchanged, for streams where only some rows move state.
    unmapped_values: str = UNMAPPED_ERROR


@dataclass(frozen=True)
class RelationshipObservationBinding:
    """An edge from each row's entity to the entity a column names.

    The named entity is found by identity among entities of
    ``target_entity_types``, tried in order; the first type that holds it wins.
    Edges are asserted on every batch, so an edge whose target appears later,
    or whose column is filled in on a later row, is still made.
    """

    relationship_type: str
    column: str
    target_entity_types: tuple[str, ...]
    display_name: str | None = None


@dataclass(frozen=True)
class ObservationBindings:
    spatial: SpatialObservationBinding | None = None
    state: StateObservationBinding | None = None
    relationships: tuple[RelationshipObservationBinding, ...] = ()

    @property
    def empty(self) -> bool:
        return self.spatial is None and self.state is None and not self.relationships


def validate_observation_bindings(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    mapping_config: dict[str, Any],
) -> ObservationBindings:
    raw = mapping_config.get(OBSERVATION_BINDINGS_KEY)
    if raw is None:
        return ObservationBindings()
    if not isinstance(raw, dict):
        raise MappingValidationError(f"{OBSERVATION_BINDINGS_KEY} must be an object.")
    unknown = sorted(set(raw) - {"spatial", "state", "relationships"})
    if unknown:
        raise MappingValidationError(f"{OBSERVATION_BINDINGS_KEY} has unsupported keys: {unknown}.")
    spatial = _spatial_binding(datatable, raw.get("spatial"))
    state = _state_binding(
        session,
        datatable=datatable,
        tenant_id=tenant_id,
        entity_type=entity_type,
        raw=raw.get("state"),
    )
    relationships = _relationship_bindings(datatable, raw.get("relationships"))
    bindings = ObservationBindings(spatial=spatial, state=state, relationships=relationships)
    if bindings.empty:
        raise MappingValidationError(
            f"{OBSERVATION_BINDINGS_KEY} must configure spatial, state or relationship projection."
        )
    return bindings


def _relationship_bindings(
    datatable: DataTable, raw: Any
) -> tuple[RelationshipObservationBinding, ...]:
    label = "observation_bindings.relationships"
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_RELATIONSHIP_BINDINGS:
        raise MappingValidationError(
            f"{label} must be a list of at most {MAX_RELATIONSHIP_BINDINGS} bindings."
        )
    bindings: list[RelationshipObservationBinding] = []
    for index, item in enumerate(raw):
        where = f"{label}[{index}]"
        if not isinstance(item, dict):
            raise MappingValidationError(f"{where} must be an object.")
        missing = sorted({"relationship_type", "column", "target_entity_types"} - set(item))
        unknown = sorted(set(item) - _RELATIONSHIP_KEYS)
        if missing or unknown:
            raise MappingValidationError(
                f"{where} has missing keys {missing} and unsupported keys {unknown}."
            )
        relationship_type = item["relationship_type"]
        if not isinstance(relationship_type, str) or not _SNAKE.fullmatch(relationship_type):
            raise MappingValidationError(f"{where}.relationship_type must be snake_case.")
        column = _column(item, "column", where)
        _validate_columns(datatable, [column], where)
        targets = item["target_entity_types"]
        if (
            not isinstance(targets, list)
            or not 1 <= len(targets) <= 9
            or not all(isinstance(value, str) and _SNAKE.fullmatch(value) for value in targets)
            or len(set(targets)) != len(targets)
        ):
            raise MappingValidationError(
                f"{where}.target_entity_types must list 1-9 unique snake_case entity types."
            )
        display_name = item.get("display_name")
        if display_name is not None and (not isinstance(display_name, str) or not display_name):
            raise MappingValidationError(f"{where}.display_name must be a non-empty string.")
        bindings.append(
            RelationshipObservationBinding(
                relationship_type=relationship_type,
                column=column,
                target_entity_types=tuple(targets),
                display_name=display_name,
            )
        )
    return tuple(bindings)


def _spatial_binding(
    datatable: DataTable,
    raw: Any,
) -> SpatialObservationBinding | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise MappingValidationError("observation_bindings.spatial must be an object.")
    missing = sorted(_SPATIAL_REQUIRED - set(raw))
    unknown = sorted(set(raw) - _SPATIAL_REQUIRED - _SPATIAL_OPTIONAL)
    if missing or unknown:
        raise MappingValidationError(
            "observation_bindings.spatial has "
            f"missing keys {missing} and unsupported keys {unknown}."
        )
    required = [_column(raw, key, "observation_bindings.spatial") for key in _SPATIAL_REQUIRED]
    _validate_columns(datatable, required, "observation_bindings.spatial")
    optional = {
        key: _optional_column(raw, key, "observation_bindings.spatial") for key in _SPATIAL_OPTIONAL
    }
    optional_columns = [value for value in optional.values() if value is not None]
    if optional_columns:
        _validate_columns(datatable, optional_columns, "observation_bindings.spatial")
    quaternion_values = tuple(optional[key] for key in _QUATERNION_KEYS)
    if any(value is not None for value in quaternion_values) and not all(
        value is not None for value in quaternion_values
    ):
        raise MappingValidationError(
            "observation_bindings.spatial quaternion columns must be supplied together."
        )
    quaternion = (
        cast(tuple[str, str, str, str], tuple(str(value) for value in quaternion_values))
        if all(value is not None for value in quaternion_values)
        else None
    )
    dimension_values = tuple(optional[key] for key in _DIMENSION_KEYS)
    if any(value is not None for value in dimension_values) and not all(
        value is not None for value in dimension_values
    ):
        raise MappingValidationError(
            "observation_bindings.spatial dimension columns must be supplied together."
        )
    dimensions = (
        cast(tuple[str, str, str], tuple(str(value) for value in dimension_values))
        if all(value is not None for value in dimension_values)
        else None
    )
    return SpatialObservationBinding(
        frame_entity_id_column=str(raw["frame_entity_id_column"]),
        x_m_column=str(raw["x_m_column"]),
        y_m_column=str(raw["y_m_column"]),
        z_m_column=str(raw["z_m_column"]),
        observed_at_column=str(raw["observed_at_column"]),
        confidence_column=optional["confidence_column"],
        dimensions_columns=dimensions,
        quaternion_columns=quaternion,
    )


def _state_binding(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    raw: Any,
) -> StateObservationBinding | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise MappingValidationError("observation_bindings.state must be an object.")
    unknown = sorted(set(raw) - _STATE_KEYS)
    missing = sorted({"value_column", "observed_at_column", "value_to_state"} - set(raw))
    if missing or unknown:
        raise MappingValidationError(
            f"observation_bindings.state has missing keys {missing} and unsupported keys {unknown}."
        )
    value_column = _column(raw, "value_column", "observation_bindings.state")
    observed_at_column = _column(raw, "observed_at_column", "observation_bindings.state")
    context = raw.get("context_columns", [])
    if (
        not isinstance(context, list)
        or len(context) > 32
        or not all(isinstance(value, str) for value in context)
        or len(set(context)) != len(context)
    ):
        raise MappingValidationError(
            "observation_bindings.state.context_columns must contain at most 32 unique columns."
        )
    _validate_columns(
        datatable,
        [value_column, observed_at_column, *context],
        "observation_bindings.state",
    )
    value_to_state = raw.get("value_to_state")
    if (
        not isinstance(value_to_state, dict)
        or not value_to_state
        or len(value_to_state) > 64
        or not all(
            isinstance(key, str) and key and isinstance(value, str) and value
            for key, value in value_to_state.items()
        )
    ):
        raise MappingValidationError(
            "observation_bindings.state.value_to_state must map 1-64 source values to states."
        )
    states = _entity_type_states(
        session,
        datatable=datatable,
        tenant_id=tenant_id,
        entity_type=entity_type,
    )
    default_state = raw.get("default_state")
    if default_state is not None and (not isinstance(default_state, str) or not default_state):
        raise MappingValidationError(
            "observation_bindings.state.default_state must be a declared state name."
        )
    configured_states = set(value_to_state.values())
    if default_state is not None:
        configured_states.add(default_state)
    invalid_states = sorted(configured_states - states)
    if invalid_states:
        raise MappingValidationError(
            "observation_bindings.state.value_to_state references undeclared states: "
            f"{invalid_states}."
        )
    unmapped_values = raw.get("unmapped_values", UNMAPPED_ERROR)
    if unmapped_values not in (UNMAPPED_ERROR, UNMAPPED_IGNORE):
        raise MappingValidationError(
            "observation_bindings.state.unmapped_values must be 'error' or 'ignore'."
        )
    if unmapped_values == UNMAPPED_IGNORE and default_state is not None:
        raise MappingValidationError(
            "observation_bindings.state.default_state cannot be combined with "
            "unmapped_values 'ignore'."
        )
    return StateObservationBinding(
        value_column=value_column,
        observed_at_column=observed_at_column,
        value_to_state=dict(value_to_state),
        default_state=default_state,
        context_columns=tuple(context),
        unmapped_values=unmapped_values,
    )


def _entity_type_states(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> set[str]:
    definition = get_type_definition_by_name(
        session,
        tenant_id=tenant_id,
        project_id=datatable.project_id,
        name=entity_type,
    )
    raw_states = (
        (definition.operational_config or {}).get("states")
        if definition is not None and definition.deprecated_at is None
        else []
    ) or []
    return {
        str(item if isinstance(item, str) else item.get("name"))
        for item in raw_states
        if isinstance(item, str) or isinstance(item, dict) and isinstance(item.get("name"), str)
    }


def _column(raw: dict[str, Any], key: str, label: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise MappingValidationError(f"{label}.{key} must be a non-empty column name.")
    return value


def _optional_column(raw: dict[str, Any], key: str, label: str) -> str | None:
    value = raw.get(key)
    return None if value is None else _column(raw, key, label)


__all__ = [
    "OBSERVATION_BINDINGS_KEY",
    "UNMAPPED_ERROR",
    "UNMAPPED_IGNORE",
    "ObservationBindings",
    "RelationshipObservationBinding",
    "SpatialObservationBinding",
    "StateObservationBinding",
    "validate_observation_bindings",
]
