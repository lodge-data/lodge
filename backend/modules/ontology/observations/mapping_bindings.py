"""Apply approved mapping-owned spatial and lifecycle observation bindings."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, cast

import pandas as pd
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.asset_locators import datatable_row_locator
from backend.modules.ontology.entity_survivors import fold_targets, survivor_ids
from backend.modules.ontology.observations.relationship_bindings import (
    apply_relationship_bindings,
)
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    record_state_transition,
    validate_entity_state,
)
from backend.modules.ontology.spatial.placements import (
    SpatialObservation,
    project_spatial_observations,
)
from backend.modules.ontology.tabular_mapping.common import _json_safe
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.observation_bindings import (
    UNMAPPED_IGNORE,
    SpatialObservationBinding,
    StateObservationBinding,
    validate_observation_bindings,
)


@dataclass(frozen=True)
class ObservationBindingResult:
    spatial_projection_count: int = 0
    state_observation_count: int = 0
    relationships_asserted: int = 0
    relationships_unresolved: int = 0


def apply_observation_bindings(
    session: Session,
    *,
    project: Project,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
    frame: pd.DataFrame,
    actor_id: uuid.UUID | None,
    relationships: bool = True,
) -> ObservationBindingResult:
    """Project one normalized batch according to its approved ontology mapping.

    ``relationships=False`` defers relationship bindings, for a caller that
    applies several tables and asserts edges once every table's entities exist
    (``apply_relationship_rows``).
    """

    config = dict(mapping.mapping_config or {})
    entity_type = str(config.get("entity_type") or "")
    bindings = validate_observation_bindings(
        session,
        datatable=datatable,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        mapping_config=config,
    )
    if bindings.empty:
        return ObservationBindingResult()
    rows = list(frame.to_dict(orient="records"))
    entities = _entities_for_rows(
        session,
        mapping=mapping,
        datatable=datatable,
        config=config,
        rows=rows,
    )
    spatial_count = _apply_spatial(
        session,
        project=project,
        datatable=datatable,
        mapping=mapping,
        binding=bindings.spatial,
        rows=rows,
        entities=entities,
        actor_id=actor_id,
    )
    state_count = _apply_states(
        session,
        datatable=datatable,
        mapping=mapping,
        binding=bindings.state,
        rows=rows,
        entities=entities,
        actor_id=actor_id,
    )
    asserted = unresolved = 0
    if relationships:
        asserted, unresolved = apply_relationship_bindings(
            session,
            project=project,
            datatable=datatable,
            mapping=mapping,
            bindings=bindings.relationships,
            rows=rows,
            entities=entities,
        )
    return ObservationBindingResult(
        spatial_projection_count=spatial_count,
        state_observation_count=state_count,
        relationships_asserted=asserted,
        relationships_unresolved=unresolved,
    )


def apply_relationship_rows(
    session: Session,
    *,
    project: Project,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
    frame: pd.DataFrame,
) -> tuple[int, int]:
    """Assert the mapping's relationship bindings for rows already applied.

    ``(asserted, unresolved)``. Rows must have been applied first, so every row's
    own entity exists.
    """

    config = dict(mapping.mapping_config or {})
    bindings = validate_observation_bindings(
        session,
        datatable=datatable,
        tenant_id=project.tenant_id,
        entity_type=str(config.get("entity_type") or ""),
        mapping_config=config,
    )
    if not bindings.relationships:
        return 0, 0
    rows = list(frame.to_dict(orient="records"))
    entities = _entities_for_rows(
        session, mapping=mapping, datatable=datatable, config=config, rows=rows
    )
    return apply_relationship_bindings(
        session,
        project=project,
        datatable=datatable,
        mapping=mapping,
        bindings=bindings.relationships,
        rows=rows,
        entities=entities,
    )


def incoming_mapping_row_keys(
    *,
    datatable: DataTable,
    mapping_config: dict[str, Any],
    frame: pd.DataFrame,
) -> list[str]:
    return _mapping_row_keys(
        datatable=datatable,
        config=mapping_config,
        rows=list(frame.to_dict(orient="records")),
    )


def known_mapping_row_keys(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    row_keys: set[str],
) -> set[str]:
    if not row_keys:
        return set()
    return set(
        session.exec(
            select(EntityTabularContribution.row_key)
            .where(col(EntityTabularContribution.mapping_id) == mapping.id)
            .where(col(EntityTabularContribution.project_id) == mapping.project_id)
            .where(col(EntityTabularContribution.row_key).in_(row_keys))
            .where(col(EntityTabularContribution.entity_id).is_not(None))
        ).all()
    )


def _entities_for_rows(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    config: dict[str, Any],
    rows: list[dict[str, Any]],
) -> list[Entity]:
    found = find_entities_for_rows(
        session, mapping=mapping, datatable=datatable, config=config, rows=rows
    )
    missing = sum(entity is None for entity in found)
    if missing:
        raise RuntimeError(
            f"observation mapping did not materialize an entity for every input identity: "
            f"{missing} of {len(rows)} rows of {datatable.display_name} have no readable "
            f"record for identity columns {config.get('identity_columns')}"
        )
    return [entity for entity in found if entity is not None]


def find_entities_for_rows(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    config: dict[str, Any],
    rows: list[dict[str, Any]],
) -> list[Entity | None]:
    """The entity a new fact about each row lands on, or None where none exists yet.

    A row whose entity was merged into another resolves to the survivor. A merged
    entity with a record requirement of its own keeps its facts (``fold_targets``),
    so that row resolves to the merged entity although the merge archived it.
    """

    row_keys = _mapping_row_keys(datatable=datatable, config=config, rows=rows)
    contributions = session.exec(
        select(EntityTabularContribution)
        .where(col(EntityTabularContribution.mapping_id) == mapping.id)
        .where(col(EntityTabularContribution.project_id) == mapping.project_id)
        .where(col(EntityTabularContribution.row_key).in_(set(row_keys)))
        .where(col(EntityTabularContribution.entity_id).is_not(None))
        .order_by(col(EntityTabularContribution.created_at).desc())
    ).all()
    entity_id_by_key: dict[str, uuid.UUID] = {}
    for contribution in contributions:
        if contribution.entity_id is not None:
            entity_id_by_key.setdefault(contribution.row_key, contribution.entity_id)
    survivors = survivor_ids(
        session, project_id=mapping.project_id, entity_ids=set(entity_id_by_key.values())
    )
    targets = fold_targets(
        session,
        project_id=mapping.project_id,
        entity_ids=survivors,
        survivors=survivors,
    )
    kept_apart = {
        entity_id
        for entity_id, target in targets.items()
        if target == entity_id and survivors[entity_id] != entity_id
    }
    entity_by_id = {
        entity.id: entity
        for entity in session.exec(
            select(Entity)
            .where(col(Entity.project_id) == mapping.project_id)
            .where(col(Entity.id).in_(set(targets.values())))
            .where(col(Entity.archived_at).is_(None) | col(Entity.id).in_(kept_apart))
        ).all()
    }
    return [
        entity_by_id.get(targets[entity_id_by_key[row_key]])
        if row_key in entity_id_by_key
        else None
        for row_key in row_keys
    ]


def _mapping_row_keys(
    *,
    datatable: DataTable,
    config: dict[str, Any],
    rows: list[dict[str, Any]],
) -> list[str]:
    columns = config.get("identity_columns")
    if (
        not isinstance(columns, list)
        or not columns
        or not all(isinstance(value, str) for value in columns)
    ):
        raise ValueError("active observation mapping has invalid identity_columns")
    allow_blank = config.get("allow_blank_identity_values") is True
    return [
        _row_key(
            datatable.id,
            _identity_values(row, columns, allow_blank_values=allow_blank),
        )
        for row in rows
    ]


def _apply_spatial(
    session: Session,
    *,
    project: Project,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
    binding: SpatialObservationBinding | None,
    rows: list[dict[str, Any]],
    entities: list[Entity],
    actor_id: uuid.UUID | None,
) -> int:
    if binding is None:
        return 0
    observations: list[SpatialObservation] = []
    source_key_columns = list(datatable.pk_columns or [])
    if not source_key_columns:
        raise ValueError("a spatial observation table requires source row identity columns")
    for row, entity in zip(rows, entities):
        source_identity = _identity_values(row, source_key_columns)
        raw_pose = [
            row.get(binding.frame_entity_id_column),
            row.get(binding.x_m_column),
            row.get(binding.y_m_column),
            row.get(binding.z_m_column),
        ]
        if all(_blank(value) for value in raw_pose):
            continue
        if any(_blank(value) for value in raw_pose):
            raise ValueError("a spatial observation binding received a partial pose")
        quaternion = None
        if binding.quaternion_columns is not None:
            raw_quaternion = [row.get(column) for column in binding.quaternion_columns]
            if any(_blank(value) for value in raw_quaternion):
                raise ValueError("a spatial observation binding received a partial quaternion")
            quaternion = cast(
                tuple[float, float, float, float],
                tuple(_finite_float(value, "quaternion") for value in raw_quaternion),
            )
        dimensions = None
        if binding.dimensions_columns is not None:
            raw_dimensions = [row.get(column) for column in binding.dimensions_columns]
            if any(_blank(value) for value in raw_dimensions) and not all(
                _blank(value) for value in raw_dimensions
            ):
                raise ValueError("a spatial observation binding received partial dimensions")
            if not all(_blank(value) for value in raw_dimensions):
                dimensions = cast(
                    tuple[float, float, float],
                    tuple(_positive_float(value, "dimension") for value in raw_dimensions),
                )
        confidence = (
            None
            if binding.confidence_column is None or _blank(row.get(binding.confidence_column))
            else _finite_float(row[binding.confidence_column], "confidence")
        )
        observations.append(
            SpatialObservation(
                entity_id=entity.id,
                frame_entity_id=_uuid(row[binding.frame_entity_id_column], "spatial frame"),
                x_m=_finite_float(row[binding.x_m_column], "x_m"),
                y_m=_finite_float(row[binding.y_m_column], "y_m"),
                z_m=_finite_float(row[binding.z_m_column], "z_m"),
                observed_at=_timestamp(row[binding.observed_at_column]),
                confidence=confidence,
                orientation_quaternion=quaternion,
                dimensions_m=dimensions,
                source_locator=datatable_row_locator(
                    row_key=_row_key(datatable.id, source_identity),
                    identity=source_identity,
                ),
            )
        )
    count = project_spatial_observations(
        session,
        project_id=project.id,
        source_asset_id=datatable.id,
        observations=observations,
        actor_id=actor_id,
        projector_id=f"observation_mapping:{mapping.id}",
    )
    if count != len(observations):
        raise ValueError("one or more mapped spatial observations had no visible site model")
    return count


def _apply_states(
    session: Session,
    *,
    datatable: DataTable,
    mapping: TabularOntologyMapping,
    binding: StateObservationBinding | None,
    rows: list[dict[str, Any]],
    entities: list[Entity],
    actor_id: uuid.UUID | None,
) -> int:
    if binding is None:
        return 0
    latest: dict[uuid.UUID, tuple[datetime, Entity, dict[str, Any]]] = {}
    for row, entity in zip(rows, entities):
        if (
            binding.unmapped_values == UNMAPPED_IGNORE
            and _state_value(row.get(binding.value_column)) not in binding.value_to_state
        ):
            # Filtered before choosing the latest row: a later row that does not
            # move state must not hide an earlier one in the same batch that does.
            continue
        observed_at = _timestamp(row[binding.observed_at_column])
        prior = latest.get(entity.id)
        if prior is None or observed_at >= prior[0]:
            latest[entity.id] = (observed_at, entity, row)
    applied = 0
    for observed_at, entity, row in latest.values():
        source_value = _state_value(row.get(binding.value_column))
        target_state = binding.value_to_state.get(source_value, binding.default_state)
        if target_state is None:
            raise ValueError(
                f"observation value {source_value!r} has no configured lifecycle state"
            )
        validate_entity_state(session, entity, target_state)
        state = ensure_object_state(
            session,
            entity,
            actor_kind="system",
            actor_id=actor_id,
        )
        prior_time = _state_context_time(state.state_context)
        if prior_time is not None and observed_at < prior_time:
            continue
        state.state_context = {
            "source": "observation_mapping",
            "mapping_id": str(mapping.id),
            "datatable_id": str(datatable.id),
            "observed_at": observed_at.isoformat(),
            **{column: _json_safe(row.get(column)) for column in binding.context_columns},
        }
        session.add(state)
        record_state_transition(
            session,
            object_state=state,
            entity=entity,
            to_state=target_state,
            actor_kind="system",
            actor_id=actor_id,
        )
        applied += 1
    return applied


def _timestamp(value: Any) -> datetime:
    try:
        parsed = pd.Timestamp(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("observation timestamp is invalid") from exc
    if pd.isna(parsed):
        raise ValueError("observation timestamp is missing")
    value_datetime = parsed.to_pydatetime()
    if value_datetime.tzinfo is None:
        return value_datetime.replace(tzinfo=timezone.utc)
    return value_datetime.astimezone(timezone.utc)


def _state_context_time(context: dict[str, Any] | None) -> datetime | None:
    raw = (context or {}).get("observed_at")
    return None if raw is None else _timestamp(raw)


def _state_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if _blank(value):
        return "null"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _finite_float(value: Any, label: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"observation {label} must be numeric") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"observation {label} must be finite")
    return parsed


def _positive_float(value: Any, label: str) -> float:
    parsed = _finite_float(value, label)
    if parsed <= 0:
        raise ValueError(f"observation {label} must be positive")
    return parsed


def _uuid(value: Any, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"observation {label} must be a UUID") from exc


def _blank(value: Any) -> bool:
    if value is None or isinstance(value, str) and value == "":
        return True
    try:
        missing = pd.isna(value)
        return bool(missing) if isinstance(missing, bool) else False
    except (TypeError, ValueError):
        return False


__all__ = [
    "ObservationBindingResult",
    "apply_observation_bindings",
    "apply_relationship_rows",
    "find_entities_for_rows",
    "incoming_mapping_row_keys",
    "known_mapping_row_keys",
]
