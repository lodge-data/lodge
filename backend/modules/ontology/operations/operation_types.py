"""Create and update operational ontology action type definitions."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OPERATION_ADAPTERS,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations.approver_policy import validate_approver_policy
from backend.modules.ontology.operations.effect_shapes import moves_target_state
from backend.modules.ontology.operations.effect_validation import validate_effect_schema
from backend.modules.ontology.operations.errors import (
    OperationTypeNameConflict,
    OperationValidationError,
)
from backend.modules.ontology.operations.object_state import (
    active_entity_type_named,
    state_names,
)
from backend.modules.ontology.operations.output_review import validate_output_review_policy
from backend.modules.ontology.operations.resource_task_reservations import (
    validate_role_reservation,
)
from backend.modules.ontology.operations.resource_task_selection import (
    validate_role_selector,
)
from backend.modules.ontology.operations.run_validation import (
    _validate_approval_policy,
    _validate_operation_states_against_entity_type,
    _validate_parameter_schema,
    _validate_review_decisions_against_entity_type,
    _validate_type_name,
)
from backend.modules.ontology.operations.type_revisions import record_operation_type_revision
from backend.modules.project_branches.copy_on_write import ensure_working_copy


def _validate_adapter_config(
    execution_adapter: str,
    adapter_config: dict[str, Any],
    *,
    parameter_schema: dict[str, Any] | None = None,
) -> None:
    """Adapter-specific config validation at type definition time.

    The email adapter's config carries only the sender identity, and even
    that is optional: ``from_address`` and ``reply_to`` fall back to the
    tenant's Resend integration config (encrypted tenant secrets
    ``resend.from_address`` / ``resend.reply_to``, set on the admin
    Integrations page) when omitted, so an ``email`` type can be defined with
    an empty adapter_config and still send. A value supplied inline must be a
    valid address, so a typo fails at definition time rather than at send
    time. The Resend API key lives only in the tenant-secrets store (key
    ``resend.api_key``) and must never be placed in adapter_config.
    """
    from types import SimpleNamespace

    from backend.modules.ontology.operations.connections import operation_connection_requirement

    operation_connection_requirement(
        SimpleNamespace(
            execution_adapter=execution_adapter,
            adapter_config=adapter_config,
        )
    )
    if execution_adapter == "connector_write":
        from backend.modules.ontology.operations.connector_write import validate_config

        validate_config(adapter_config, parameter_schema)
        return
    if execution_adapter == "function":
        if not (adapter_config or {}).get("function_id"):
            raise OperationValidationError("function adapter requires adapter_config.function_id")
        from backend.modules.ontology.operations.function_graph_snapshot import (
            validate_graph_snapshot_config,
        )

        config = adapter_config or {}
        if "save_tables" in config and not isinstance(config["save_tables"], bool):
            raise OperationValidationError("function save_tables must be a boolean")
        from backend.modules.ontology.operations.function_limits import function_runtime_seconds

        function_runtime_seconds(config)
        validate_graph_snapshot_config(config.get("graph_snapshot"))
        output_parameters = config.get("output_parameters")
        if output_parameters is not None and (
            not isinstance(output_parameters, list)
            or not output_parameters
            or any(
                not isinstance(value, str) or not value.strip() or len(value) > 128
                for value in output_parameters
            )
            or len(set(output_parameters)) != len(output_parameters)
        ):
            raise OperationValidationError(
                "function output_parameters must contain unique non-empty names"
            )
        if output_parameters is not None:
            schema = parameter_schema or {}
            declared_properties = schema.get("properties")
            if not isinstance(declared_properties, dict) or any(
                name not in declared_properties for name in output_parameters
            ):
                raise OperationValidationError(
                    "function output_parameters must be declared in parameter_schema.properties"
                )
            required = schema.get("required", [])
            if isinstance(required, list) and set(output_parameters).intersection(required):
                raise OperationValidationError(
                    "function output_parameters must not be required caller parameters"
                )
        return
    if execution_adapter == "agent_task":
        if not (adapter_config or {}).get("agent_task_id"):
            raise OperationValidationError(
                "agent_task adapter requires adapter_config.agent_task_id"
            )
        return
    if execution_adapter == "model_inference":
        from backend.modules.ontology.operations.model_inference import (
            validate_model_inference_config,
        )

        validate_model_inference_config(adapter_config)
        return
    if execution_adapter == "media_comparison":
        config = adapter_config or {}
        if not config.get("before_file_id") or not config.get("after_file_id"):
            raise OperationValidationError(
                "media_comparison adapter requires before_file_id and after_file_id"
            )
        return
    if execution_adapter == "observation_identity_correction":
        if adapter_config:
            raise OperationValidationError(
                "observation_identity_correction takes its asserted source cohort from "
                "operation parameters; adapter_config must be empty"
            )
        return
    if execution_adapter == "resource_task":
        config = adapter_config or {}
        _validate_resource_roles(config)
        driver = config.get("driver")
        if driver not in (
            None,
            "spatial_simulation",
            "spatial_candidate_selection",
            "external_task",
        ):
            raise OperationValidationError(f"unsupported resource_task driver {driver!r}")
        if driver == "spatial_simulation":
            from backend.modules.ontology.operations.resource_task_spatial import (
                validate_spatial_simulation_config,
            )

            validate_spatial_simulation_config(config)
        if driver == "spatial_candidate_selection":
            from backend.modules.ontology.operations.resource_task_spatial_selection import (
                validate_spatial_candidate_selection_config,
            )

            validate_spatial_candidate_selection_config(config)
        for key in (
            "target_executing_state",
            "target_succeeded_state",
            "target_failed_state",
            "target_cancelled_state",
        ):
            state = config.get(key)
            if state is not None and (not isinstance(state, str) or not state.strip()):
                raise OperationValidationError(
                    f"resource_task {key} must be a non-empty state name"
                )
        if driver == "external_task":
            from backend.modules.ontology.operations.resource_task_external import (
                validate_external_task_config,
            )

            validate_external_task_config(config)
        return
    if execution_adapter == "route_planning":
        config = adapter_config or {}
        for key in ("resource_entity_ids", "stop_entity_ids"):
            values = config.get(key)
            parameter_name = config.get(f"{key}_parameter")
            if values is None and isinstance(parameter_name, str) and parameter_name:
                continue
            if not isinstance(values, list) or not values:
                raise OperationValidationError(
                    f"route_planning adapter requires {key} or {key}_parameter"
                )
            try:
                for entity_id in values:
                    uuid.UUID(str(entity_id))
            except (TypeError, ValueError) as exc:
                raise OperationValidationError(f"route_planning {key} must contain UUIDs") from exc
        if config.get("profile", "delivery") not in {"delivery", "sales"}:
            raise OperationValidationError("route_planning profile must be delivery or sales")
        resource_resulting_state = config.get("resource_resulting_state")
        if resource_resulting_state is not None and (
            not isinstance(resource_resulting_state, str) or not resource_resulting_state.strip()
        ):
            raise OperationValidationError(
                "route_planning resource_resulting_state must be a non-empty state name"
            )
        stop_resulting_state = config.get("stop_resulting_state")
        if stop_resulting_state is not None and (
            not isinstance(stop_resulting_state, str) or not stop_resulting_state.strip()
        ):
            raise OperationValidationError(
                "route_planning stop_resulting_state must be a non-empty state name"
            )
        return
    if execution_adapter != "email":
        return
    from_address = str(adapter_config.get("from_address") or "").strip()
    if from_address and "@" not in from_address:
        raise OperationValidationError(
            "email adapter adapter_config.from_address must be an email address"
        )
    reply_to = str(adapter_config.get("reply_to") or "").strip()
    if reply_to and "@" not in reply_to:
        raise OperationValidationError(
            "email adapter adapter_config.reply_to must be an email address"
        )


def _validate_resource_roles(adapter_config: dict[str, Any]) -> None:
    roles = (adapter_config or {}).get("roles")
    if not isinstance(roles, list) or not roles:
        raise OperationValidationError("resource_task adapter requires roles")
    names: set[str] = set()
    for role in roles:
        if not isinstance(role, dict):
            raise OperationValidationError("resource_task roles must be objects")
        name = role.get("name")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise OperationValidationError("resource_task role names must be non-empty and unique")
        names.add(name)
        validate_role_selector(role)
        validate_role_reservation(role)
        for key in ("required_states", "alternative_entity_refs"):
            values = role.get(key, [])
            if not isinstance(values, list) or any(
                not isinstance(value, str) or not value.strip() for value in values
            ):
                raise OperationValidationError(
                    f"resource_task role {name!r} {key} must be a list of strings"
                )


def _validate_resource_task_states(
    entity_type: EntityTypeDefinition,
    adapter_config: dict[str, Any],
) -> None:
    declared = state_names(entity_type)
    for key in (
        "target_executing_state",
        "target_succeeded_state",
        "target_failed_state",
        "target_cancelled_state",
    ):
        state = adapter_config.get(key)
        if state is not None and state not in declared:
            raise OperationValidationError(
                f"resource_task {key} must reference a declared operational state"
            )


def _validate_action_target_type(
    entity_type: EntityTypeDefinition,
    *,
    allowed_source_states: list[str],
    resulting_state: str | None,
    effect_schema: dict[str, Any] | None,
) -> None:
    """An operational target's states must be declared; a world target has none to name.

    A world record (a part, a vendor, a person) carries no state lifecycle, so
    an action on one changes properties and links only: it is available in
    any case and never moves the target's state.
    """
    if entity_type.stratum == STRATUM_OPERATIONAL:
        _validate_operation_states_against_entity_type(
            entity_type,
            allowed_source_states=allowed_source_states,
            resulting_state=resulting_state,
        )
        return
    stateful = {
        "allowed_source_states": bool(allowed_source_states),
        "resulting_state": bool(resulting_state),
    }
    for index, effect in enumerate((effect_schema or {}).get("effects") or []):
        if moves_target_state(effect):
            stateful[f"effect_schema.effects[{index}].state"] = True
    named = [field for field, used in stateful.items() if used]
    if named:
        raise OperationValidationError(
            f"{entity_type.name!r} is a world type, which has no states, so an action on it "
            f"cannot use {', '.join(named)}; drop them, or move the state of a linked "
            "operational record instead (entity_ref linked:<relationship>)"
        )


# Partial unique index on (tenant_id, project_id, project_branch_id, name)
# WHERE status = 'active', NULLS NOT DISTINCT; see OntologyOperationTypeDefinition.
_ACTIVE_NAME_INDEX = "uq_ontology_operation_type_project_name_active"


def _active_type_with_name(
    session: Session,
    *,
    project: Project,
    name: str,
    project_branch_id: uuid.UUID | None,
) -> OntologyOperationTypeDefinition | None:
    """The active type that owns ``name`` in the same slot the unique index guards."""
    return session.exec(
        select(OntologyOperationTypeDefinition)
        .where(OntologyOperationTypeDefinition.tenant_id == project.tenant_id)
        .where(OntologyOperationTypeDefinition.project_id == project.id)
        .where(
            col(OntologyOperationTypeDefinition.project_branch_id).is_not_distinct_from(
                project_branch_id
            )
        )
        .where(OntologyOperationTypeDefinition.name == name)
        .where(OntologyOperationTypeDefinition.status == "active")
    ).first()


def _refuse_taken_name(
    session: Session,
    *,
    project: Project,
    name: str,
    target_entity_type: str,
    project_branch_id: uuid.UUID | None,
) -> None:
    existing = _active_type_with_name(
        session, project=project, name=name, project_branch_id=project_branch_id
    )
    if existing is not None:
        raise OperationTypeNameConflict(
            name=name,
            existing_id=existing.id,
            existing_target_entity_type=existing.target_entity_type,
            requested_target_entity_type=target_entity_type,
        )


def create_operation_type(
    session: Session,
    *,
    project: Project,
    name: str,
    display_name: str,
    target_entity_type: str,
    description: str | None = None,
    parameter_schema: dict[str, Any] | None = None,
    allowed_source_states: list[str] | None = None,
    resulting_state: str | None = None,
    approval_policy: dict[str, Any] | None = None,
    side_effect_kind: str = "none",
    execution_adapter: str = "noop",
    adapter_config: dict[str, Any] | None = None,
    effect_schema: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
    operation_type_id: uuid.UUID | None = None,
) -> OntologyOperationTypeDefinition:
    """Create an active operation type. ``operation_type_id`` lets a caller that
    writes references to the new row before creating it choose its id."""
    _validate_type_name(name)
    _validate_type_name(target_entity_type)
    _refuse_taken_name(
        session,
        project=project,
        name=name,
        target_entity_type=target_entity_type,
        project_branch_id=current_project_branch_id(),
    )
    if execution_adapter not in OPERATION_ADAPTERS:
        raise OperationValidationError(f"unsupported execution adapter {execution_adapter!r}")
    _validate_adapter_config(
        execution_adapter,
        adapter_config or {},
        parameter_schema=parameter_schema,
    )
    _validate_parameter_schema(parameter_schema or {})
    _validate_approval_policy(approval_policy or {})
    validate_output_review_policy(approval_policy or {}, execution_adapter=execution_adapter)
    validate_approver_policy(session, project=project, policy=approval_policy or {})
    entity_type = active_entity_type_named(
        session, tenant_id=project.tenant_id, project_id=project.id, name=target_entity_type
    )
    if entity_type is None:
        raise OperationValidationError(f"target entity type {target_entity_type!r} is not active")
    _validate_action_target_type(
        entity_type,
        allowed_source_states=allowed_source_states or [],
        resulting_state=resulting_state,
        effect_schema=effect_schema,
    )
    if execution_adapter == "resource_task":
        _validate_resource_task_states(entity_type, adapter_config or {})
    _validate_review_decisions_against_entity_type(
        entity_type,
        approval_policy=approval_policy or {},
    )
    validate_effect_schema(
        session,
        project=project,
        target_entity_type=target_entity_type,
        effect_schema=effect_schema or {},
        parameter_schema=parameter_schema or {},
        resulting_state=resulting_state,
    )

    row = OntologyOperationTypeDefinition(
        id=operation_type_id or uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=display_name,
        description=description,
        target_entity_type=target_entity_type,
        parameter_schema=parameter_schema or {},
        allowed_source_states=list(allowed_source_states or []),
        resulting_state=resulting_state,
        approval_policy=approval_policy or {},
        side_effect_kind=side_effect_kind,
        execution_adapter=execution_adapter,
        adapter_config=adapter_config or {},
        effect_schema=effect_schema or {},
        created_by=actor_id,
    )
    # Flush the caller's pending work first so a savepoint rollback below can
    # only discard this row. The savepoint keeps the transaction usable when a
    # concurrent create claims the name between the check above and the insert.
    session.flush()
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError as exc:
        if _ACTIVE_NAME_INDEX not in str(exc.orig):
            raise
        _refuse_taken_name(
            session,
            project=project,
            name=name,
            target_entity_type=target_entity_type,
            project_branch_id=row.project_branch_id,
        )
        raise
    record_operation_type_revision(session, row, actor_id=actor_id)
    return row


def update_operation_type(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    project: Project,
    display_name: str | None = None,
    description: str | None = None,
    target_entity_type: str | None = None,
    parameter_schema: dict[str, Any] | None = None,
    allowed_source_states: list[str] | None = None,
    resulting_state: str | None = None,
    approval_policy: dict[str, Any] | None = None,
    side_effect_kind: str | None = None,
    execution_adapter: str | None = None,
    adapter_config: dict[str, Any] | None = None,
    effect_schema: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
) -> OntologyOperationTypeDefinition:
    if operation_type.project_id != project.id or operation_type.tenant_id != project.tenant_id:
        raise OperationValidationError("operation type is outside project scope")
    if target_entity_type is not None and target_entity_type != operation_type.target_entity_type:
        raise OperationValidationError(
            "target_entity_type cannot be changed; create a new operation type or use "
            "an ontology migration to move references"
        )
    next_target = operation_type.target_entity_type
    _validate_type_name(next_target)
    next_adapter = execution_adapter or operation_type.execution_adapter
    if next_adapter not in OPERATION_ADAPTERS:
        raise OperationValidationError(f"unsupported execution adapter {next_adapter!r}")
    next_adapter_config = (
        adapter_config if adapter_config is not None else operation_type.adapter_config
    )
    next_parameter_schema = (
        parameter_schema if parameter_schema is not None else operation_type.parameter_schema
    )
    _validate_adapter_config(
        next_adapter,
        next_adapter_config,
        parameter_schema=next_parameter_schema,
    )
    next_approval_policy = (
        approval_policy if approval_policy is not None else operation_type.approval_policy
    )
    next_allowed_states = (
        allowed_source_states
        if allowed_source_states is not None
        else operation_type.allowed_source_states
    )
    next_effect_schema = (
        effect_schema if effect_schema is not None else operation_type.effect_schema
    )

    _validate_parameter_schema(next_parameter_schema or {})
    _validate_approval_policy(next_approval_policy or {})
    validate_output_review_policy(next_approval_policy or {}, execution_adapter=next_adapter)
    validate_approver_policy(session, project=project, policy=next_approval_policy or {})
    entity_type = active_entity_type_named(
        session, tenant_id=project.tenant_id, project_id=project.id, name=next_target
    )
    if entity_type is None:
        raise OperationValidationError(f"target entity type {next_target!r} is not active")
    _validate_action_target_type(
        entity_type,
        allowed_source_states=next_allowed_states or [],
        resulting_state=resulting_state,
        effect_schema=next_effect_schema,
    )
    if next_adapter == "resource_task":
        _validate_resource_task_states(entity_type, next_adapter_config or {})
    _validate_review_decisions_against_entity_type(
        entity_type,
        approval_policy=next_approval_policy or {},
    )
    validate_effect_schema(
        session,
        project=project,
        target_entity_type=next_target,
        effect_schema=next_effect_schema or {},
        parameter_schema=next_parameter_schema or {},
        resulting_state=resulting_state,
    )

    # Editing a Main-owned type from a branch forks it first; assigning the
    # Main row in place is refused by the branch write guard.
    try:
        operation_type = ensure_working_copy(
            session,
            operation_type,
            resource_kind=AssetKind.ONTOLOGY_OPERATION.value,
            display_name=operation_type.display_name,
            actor_id=actor_id,
        )
    except ValueError as exc:
        raise OperationValidationError(str(exc)) from exc
    if display_name is not None:
        operation_type.display_name = display_name
    operation_type.description = description
    operation_type.parameter_schema = next_parameter_schema or {}
    operation_type.allowed_source_states = list(next_allowed_states or [])
    operation_type.resulting_state = resulting_state
    operation_type.approval_policy = next_approval_policy or {}
    operation_type.side_effect_kind = side_effect_kind or operation_type.side_effect_kind
    operation_type.execution_adapter = next_adapter
    operation_type.adapter_config = next_adapter_config
    operation_type.effect_schema = next_effect_schema or {}
    session.add(operation_type)
    session.flush()
    # A no-op edit, or one to labels only, records nothing.
    record_operation_type_revision(session, operation_type, actor_id=actor_id)
    return operation_type
