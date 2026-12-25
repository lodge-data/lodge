"""Worker-backed governed route planning over project-owned ontology objects."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_profiles.hand_edits import not_applied_entries
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.operations.authority import run_write_authority
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.object_state import (
    ensure_branch_entity,
    ensure_object_state,
    record_state_transition,
    validate_entity_state,
)
from backend.modules.ontology.operations.progress import record_operation_progress
from backend.modules.ontology.operations.protected_values import effect_properties
from backend.modules.ontology.operations.run_validation import _validate_target
from backend.modules.ontology.route_planning import (
    PlanRequest,
    PlanResource,
    PlanStop,
    RoadProvider,
    plan_routes,
)
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)

ROUTE_PLANNING_PROGRESS_KIND = "ontology_route_planning"


class _RoutePlanningCancelled(Exception):
    pass


def _ids(config: dict[str, Any], parameters: dict[str, Any], key: str) -> list[uuid.UUID]:
    parameter_name = config.get(f"{key}_parameter")
    values = parameters.get(parameter_name) if isinstance(parameter_name, str) else None
    if values is None:
        values = config.get(key)
    if not isinstance(values, list) or not values:
        raise OperationValidationError(f"route planning requires {key}")
    try:
        parsed = [uuid.UUID(str(value)) for value in values]
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(f"route planning {key} must contain UUIDs") from exc
    if len(parsed) != len(set(parsed)):
        raise OperationValidationError(f"route planning {key} cannot contain duplicates")
    return parsed


def _load_entities(
    session: Session, run: OntologyOperationRun, ids: list[uuid.UUID], label: str
) -> list[Entity]:
    rows = session.exec(
        select(Entity)
        .where(col(Entity.id).in_(ids))
        .where(col(Entity.project_id) == run.project_id)
        .where(col(Entity.tenant_id) == run.tenant_id)
        .where(col(Entity.archived_at).is_(None))
        .where(owned_by_clause(Entity, run.project_branch_id))
    ).all()
    by_id = {entity.id: entity for entity in rows}
    ordered: list[Entity] = []
    for entity_id in ids:
        entity = by_id.get(entity_id)
        if entity is None:
            raise OperationValidationError(f"{label} {entity_id} is unavailable in this project")
        ordered.append(entity)
    return ordered


def _number(properties: dict[str, Any], name: str, *, default: float | None = None) -> float:
    value = properties.get(name, default)
    if value is None:
        raise OperationValidationError(f"required numeric property {name!r} is missing")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(f"property {name!r} must be numeric") from exc


def _instant(value: Any, *, default: datetime) -> datetime:
    if value in {None, ""}:
        return default
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise OperationValidationError(f"invalid route-planning timestamp {value!r}") from exc
    return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc)


def _strings(value: Any) -> frozenset[str]:
    if value is None:
        return frozenset()
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise OperationValidationError("route-planning skills must be a list of strings")
    return frozenset(value)


def _request(
    session: Session,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    resources: list[Entity],
    stops: list[Entity],
) -> PlanRequest:
    config = operation_type.adapter_config or {}
    params = run.parameters or {}
    now = utcnow()
    lat_key = str(config.get("latitude_property", "latitude"))
    lon_key = str(config.get("longitude_property", "longitude"))
    shift_start = _instant(params.get("departure_at"), default=now)
    plan_resources: list[PlanResource] = []
    for entity in resources:
        props = effect_properties(session, entity)
        latitude = _number(props, lat_key)
        longitude = _number(props, lon_key)
        plan_resources.append(
            PlanResource(
                id=str(entity.id),
                name=entity.canonical_name,
                start_latitude=latitude,
                start_longitude=longitude,
                end_latitude=_number(
                    props, str(config.get("end_latitude_property", lat_key)), default=latitude
                ),
                end_longitude=_number(
                    props, str(config.get("end_longitude_property", lon_key)), default=longitude
                ),
                capacity=_number(
                    props, str(config.get("capacity_property", "route_capacity")), default=9999
                ),
                shift_start=_instant(
                    props.get(str(config.get("shift_start_property", "shift_start"))),
                    default=shift_start,
                ),
                shift_end=_instant(
                    props.get(str(config.get("shift_end_property", "shift_end"))),
                    default=shift_start + timedelta(hours=10),
                ),
                territory=str(props.get(str(config.get("territory_property", "territory"))) or "")
                or None,
                skills=_strings(props.get(str(config.get("skills_property", "skills")))),
            )
        )
    plan_stops: list[PlanStop] = []
    for entity in stops:
        props = effect_properties(session, entity)
        plan_stops.append(
            PlanStop(
                id=str(entity.id),
                name=entity.canonical_name,
                latitude=_number(props, lat_key),
                longitude=_number(props, lon_key),
                demand=_number(
                    props, str(config.get("demand_property", "route_demand")), default=0
                ),
                priority=_number(
                    props, str(config.get("priority_property", "route_priority")), default=1
                ),
                service_minutes=int(
                    _number(
                        props,
                        str(config.get("service_minutes_property", "service_minutes")),
                        default=15,
                    )
                ),
                window_start=_instant(
                    props.get(str(config.get("window_start_property", "window_start"))),
                    default=shift_start,
                )
                if props.get(str(config.get("window_start_property", "window_start")))
                else None,
                window_end=_instant(
                    props.get(str(config.get("window_end_property", "window_end"))),
                    default=shift_start,
                )
                if props.get(str(config.get("window_end_property", "window_end")))
                else None,
                territory=str(props.get(str(config.get("territory_property", "territory"))) or "")
                or None,
                required_skills=_strings(
                    props.get(str(config.get("required_skills_property", "required_skills")))
                ),
            )
        )
    return PlanRequest(
        profile=str(config.get("profile", "delivery")),
        resources=tuple(plan_resources),
        stops=tuple(plan_stops),
        objective=str(config.get("objective", "priority_then_drive_time")),
    )


def enqueue_route_planning(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    config = operation_type.adapter_config or {}
    parameters = run.parameters or {}
    resources = _load_entities(
        session, run, _ids(config, parameters, "resource_entity_ids"), "resource"
    )
    stops = _load_entities(session, run, _ids(config, parameters, "stop_entity_ids"), "stop")
    _request(session, operation_type, run, resources, stops)
    record_operation_progress(
        session,
        run=run,
        operation_kind=ROUTE_PLANNING_PROGRESS_KIND,
        stage="queued",
        detail=f"Queued {len(stops)} stops for {len(resources)} resources",
    )
    session.flush()
    return {
        "adapter": "route_planning",
        "handed_off": True,
        "target_entity_id": str(target.id),
        "resource_count": len(resources),
        "stop_count": len(stops),
    }


# The exact keys this operation writes. Static, so the whole plan's write can be
# checked before any of it happens.
_TARGET_WRITE_KEYS = ("route_plan", "route_plan_status", "route_plan_generated_at")
_RESOURCE_WRITE_KEYS = (
    "planned_route",
    "planned_route_status",
    "planned_route_operation_run_id",
)


def _assert_plan_writable(
    target: Entity,
    resources: list[Entity],
    *,
    session: Session,
) -> None:
    """Refuse the whole plan before writing any of it.

    ``apply_action_writeback`` checks the canonical ``write`` requirement of each
    entity for the run's principal, which means a refusal can land on the twentieth resource after
    nineteen have already been written. This function is a worker entry point: its
    ``except`` marks the run failed and returns normally, so the worker's commit
    still runs and those nineteen writes persist under a run reported as failed.

    Checking every entity up front makes that unreachable -- the refusal happens
    before the first write, so there is nothing partial to leave behind. It is also
    the better answer for the operator: a plan they are not entitled to write fails
    as a whole rather than half-applying.

    A savepoint was tried here first and was the wrong tool. ``is_active`` cannot
    distinguish a committed savepoint from one killed by a flush error, and
    ``savepoint.commit()`` only folds work into the still-open outer transaction --
    durability is the worker's commit, which the function's own control flow
    decides whether to reach. Three rounds of review found a distinct data-loss
    bug in that design. Validating first needs none of it.
    """

    planned = [(target, _TARGET_WRITE_KEYS)] + [
        (resource, _RESOURCE_WRITE_KEYS) for resource in resources
    ]
    for entity, keys in planned:
        try:
            require_operation(
                session,
                entity.project_id,
                AssetKind.ENTITY,
                entity.id,
                "write",
                properties=keys,
            )
        except OperationRefused as exc:
            raise OperationPolicyError("this plan writes records the run may not change") from exc


def execute_route_planning(
    session: Session, *, run_id: uuid.UUID, provider: RoadProvider | None = None
) -> None:
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event
    from backend.modules.ontology.operations.run_scope import load_operation_run

    run = load_operation_run(session, run_id)
    if run is None or run.status != "executing":
        return
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    if operation_type is None:
        _finish(session, run, "failed", "Operation type or target is unavailable")
        return
    # One resolution for the whole plan: the run's authority cannot differ between
    # the target and its resources, and the resolver is unmemoized in a worker, so
    # resolving inside the resource loop would be three authz queries per stop.
    authority = run_write_authority(session, run)
    try:
        target = _load_entities(session, run, [run.target_entity_id], "target")[0]
        _validate_target(session, operation_type, target)
        config = operation_type.adapter_config or {}
        parameters = run.parameters or {}
        resources = _load_entities(
            session, run, _ids(config, parameters, "resource_entity_ids"), "resource"
        )
        stops = _load_entities(session, run, _ids(config, parameters, "stop_entity_ids"), "stop")
        # Before any work: a plan this run is not entitled to write must fail as a
        # whole, not halfway through the resource loop.
        _assert_plan_writable(
            target,
            resources,
            session=session,
        )
        stop_resulting_state = config.get("stop_resulting_state")
        if isinstance(stop_resulting_state, str) and stop_resulting_state:
            for stop in stops:
                validate_entity_state(session, stop, stop_resulting_state)
        _progress(session, run, "matrix", "Resolving road-network travel times")
        if run.cancel_requested_at:
            _cancel(session, run, _record_event, _emit_outcome)
            return

        def cancel_check() -> None:
            session.refresh(run)
            if run.cancel_requested_at:
                raise _RoutePlanningCancelled

        plan = plan_routes(
            _request(session, operation_type, run, resources, stops),
            provider=provider,
            cancel_check=cancel_check,
        )
        _progress(session, run, "writeback", "Persisting assignments and road geometry")
        result = plan.to_dict()
        plan_properties = {
            "route_plan": result,
            "route_plan_status": "ready",
            "route_plan_generated_at": plan.generated_at,
        }
        written = apply_action_writeback(
            session,
            target,
            authority=authority,
            properties=plan_properties,
            actor_id=run.executed_by,
            operation_run_id=run.id,
        )
        not_applied = not_applied_entries(target, plan_properties, written.not_applied)
        by_resource = {route["resource"]["id"]: route for route in result["routes"]}
        resource_resulting_state = config.get("resource_resulting_state")
        for resource in resources:
            route = by_resource.get(str(resource.id))
            if route:
                resource = ensure_branch_entity(session, resource)
                persisted_route = {
                    **route,
                    "assumptions": result["assumptions"],
                    "generated_at": result["generated_at"],
                    "objective": result["objective"],
                    "operation_run_id": str(run.id),
                    "profile": result["profile"],
                    "provider": result["provider"],
                }
                if isinstance(stop_resulting_state, str) and stop_resulting_state:
                    persisted_route["stop_resulting_state"] = stop_resulting_state
                route_properties = {
                    "planned_route": persisted_route,
                    "planned_route_status": "approved",
                    "planned_route_operation_run_id": str(run.id),
                }
                written = apply_action_writeback(
                    session,
                    resource,
                    authority=authority,
                    properties=route_properties,
                    actor_id=run.executed_by,
                    operation_run_id=run.id,
                )
                not_applied += not_applied_entries(resource, route_properties, written.not_applied)
                if isinstance(resource_resulting_state, str) and resource_resulting_state:
                    validate_entity_state(session, resource, resource_resulting_state)
                    record_state_transition(
                        session,
                        object_state=ensure_object_state(
                            session,
                            resource,
                            actor_kind="operation",
                            actor_id=run.executed_by,
                            operation_run_id=run.id,
                        ),
                        entity=resource,
                        to_state=resource_resulting_state,
                        actor_kind="operation",
                        actor_id=run.executed_by,
                        operation_run_id=run.id,
                    )
        run.result = {
            **dict(run.result or {}),
            "route_planning": result,
            **({"not_applied": not_applied} if not_applied else {}),
        }
        _finish(
            session,
            run,
            "succeeded",
            f"Planned {len(result['routes'])} road routes; "
            f"{len(result['unassigned'])} stops unassigned",
        )
    except _RoutePlanningCancelled:
        _cancel(session, run, _record_event, _emit_outcome)
        return
    except Exception as exc:  # noqa: BLE001 - full error is project-authorized audit data
        _finish(session, run, "failed", str(exc))
        _record_event(session, run, "failed", actor_id=run.executed_by, payload={"error": str(exc)})
        _emit_outcome(
            session, run, "failed", actor_id=run.executed_by, error_kind=type(exc).__name__
        )
        return

    _record_event(session, run, "succeeded", actor_id=run.executed_by, payload=run.result)
    _emit_outcome(session, run, "succeeded", actor_id=run.executed_by)


def _progress(session: Session, run: OntologyOperationRun, stage: str, detail: str) -> None:
    record_operation_progress(
        session, run=run, operation_kind=ROUTE_PLANNING_PROGRESS_KIND, stage=stage, detail=detail
    )
    session.flush()


def _finish(session: Session, run: OntologyOperationRun, status: str, detail: str) -> None:
    run.status, run.error = status, detail if status == "failed" else None
    if status in {"succeeded", "cancelled"}:
        run.executed_at = utcnow()
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=ROUTE_PLANNING_PROGRESS_KIND,
        stage=status,
        detail=detail,
        status="completed" if status == "succeeded" else status,
    )


def _cancel(session: Session, run: OntologyOperationRun, record_event, emit_outcome) -> None:
    _finish(session, run, "cancelled", "Route planning cancelled")
    record_event(session, run, "cancelled", actor_id=run.executed_by)
    emit_outcome(session, run, "cancelled", actor_id=run.executed_by)


__all__ = ["enqueue_route_planning", "execute_route_planning"]
