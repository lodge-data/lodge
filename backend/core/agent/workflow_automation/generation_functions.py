"""Creation and structural validation of generated Function records."""

from __future__ import annotations

import ast
import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import ai_provenance_metadata, emitter_from_invocation
from backend.core.agent.run_python.session_executor import (
    resolve_session_file,
    session_workdir,
)
from backend.core.agent.workflow_automation.function_payload import (
    interface_schema,
    list_of_strings,
    settings_schema,
)
from backend.core.agent.workflow_automation.function_source_policy import (
    _literal_string,
    is_default_approved_package,
    package_requirement_identity,
    validate_function_import_roots,
    validate_function_package_requirements,
    validate_transform_only_function_source,
)
from backend.models.automation import Function, FunctionPackageAccessRequest
from backend.models.communications.conversations import Conversation
from backend.modules.managed_pipelines.definitions.edit_access import require_function_editable
from backend.modules.managed_pipelines.errors import ManagedPipelineConflictError
from backend.modules.project_branches.copy_on_write import ensure_working_copy

_MAX_FILE_BACKED_SOURCE_BYTES = 1_048_576


def _create_function_from_payload(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    conversation_id: uuid.UUID,
    invocation_context: AgentInvocationContext | None,
    spec: dict[str, Any],
    index: int,
) -> Function:
    name = str(spec.get("name") or "").strip()
    if not name:
        raise ValueError(f"functions[{index}].name is required")
    source_code = _function_source(
        session,
        spec,
        conversation_id=conversation_id,
        project_id=project_id,
        actor_id=actor_id,
        index=index,
    )
    existing = _existing_active_function(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        name=name,
        function_id=spec.get("function_id"),
        index=index,
    )
    package_requirements: list[str] = []
    if existing is not None:
        package_requirements = list(existing.package_requirements or [])
    if "package_requirements" in spec:
        package_requirements = list_of_strings(spec.get("package_requirements"))
    _validate_function_source(source_code, package_requirements, index=index)
    emitter = emitter_from_invocation(invocation_context, fallback_user_id=actor_id)
    ai_provenance = ai_provenance_metadata(
        origin_class="downstream_ai",
        mark_type="asset",
        traceability="whole_asset",
        action="function_authoring",
        extra={
            "function_source": "control_workflow_automation",
        },
    )["ai_provenance"]
    # Regeneration updates in place. An explicit id removes name ambiguity;
    # legacy callers still reuse the active project-scoped name.
    if existing is not None:
        existing.source_code = source_code
        if "description" in spec:
            existing.description = spec.get("description")
        if "settings_schema" in spec:
            existing.settings_schema = settings_schema(spec.get("settings_schema"))
        if "input_schema" in spec:
            existing.input_schema = interface_schema(spec.get("input_schema"), "input_schema")
        if "output_schema" in spec:
            existing.output_schema = interface_schema(spec.get("output_schema"), "output_schema")
        if "package_requirements" in spec:
            existing.package_requirements = package_requirements
        existing.provenance_emitter = _function_emitter_payload(emitter)
        existing.ai_provenance = ai_provenance
        session.add(existing)
        return existing
    function = Function(
        tenant_id=tenant_id,
        project_id=project_id,
        name=name,
        description=spec.get("description"),
        source_code=source_code,
        settings_schema=settings_schema(spec.get("settings_schema")),
        input_schema=interface_schema(spec.get("input_schema"), "input_schema"),
        output_schema=interface_schema(spec.get("output_schema"), "output_schema"),
        package_requirements=package_requirements,
        provenance_emitter=_function_emitter_payload(emitter),
        ai_provenance=ai_provenance,
        created_by=actor_id,
    )
    session.add(function)
    return function


def update_existing_function_source_from_path(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    conversation_id: uuid.UUID,
    invocation_context: AgentInvocationContext | None,
    function_id: Any,
    source_code_path: Any,
) -> Function:
    """Replace one function's source without rebuilding its workflow graph."""
    try:
        parsed_id = uuid.UUID(str(function_id))
    except (TypeError, ValueError) as exc:
        raise ValueError("function_id must be a UUID") from exc
    function = session.get(Function, parsed_id)
    if (
        function is None
        or function.project_id != project_id
        or function.tenant_id != tenant_id
        or function.archived_at is not None
    ):
        raise ValueError("function_id does not reference an active function in this project")
    try:
        require_function_editable(session, project_id=project_id, function_id=function.id)
    except ManagedPipelineConflictError as exc:
        raise ValueError(str(exc)) from exc
    source_code = _function_source(
        session,
        {"source_code_path": source_code_path},
        conversation_id=conversation_id,
        project_id=project_id,
        actor_id=actor_id,
        index=0,
    )
    package_requirements = list(function.package_requirements or [])
    _validate_function_source(source_code, package_requirements, index=0)
    emitter = emitter_from_invocation(invocation_context, fallback_user_id=actor_id)
    function = ensure_working_copy(
        session, function, resource_kind="function", display_name=function.name, actor_id=actor_id
    )
    function.source_code = source_code
    function.provenance_emitter = _function_emitter_payload(emitter)
    function.ai_provenance = ai_provenance_metadata(
        origin_class="downstream_ai",
        mark_type="asset",
        traceability="whole_asset",
        action="function_authoring",
        extra={"function_source": "control_workflow_automation"},
    )["ai_provenance"]
    session.add(function)
    return function


def _validate_function_source(
    source_code: str,
    package_requirements: list[str],
    *,
    index: int,
) -> None:
    validate_transform_only_function_source(source_code, index=index)
    validate_function_package_requirements(package_requirements, index=index)
    validate_function_import_roots(source_code, package_requirements, index=index)
    _validate_generated_function_contract(source_code, index=index)


def _function_source(
    session,
    spec: dict[str, Any],
    *,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    index: int,
) -> str:
    inline_present = "source_code" in spec and spec.get("source_code") is not None
    path_present = "source_code_path" in spec and spec.get("source_code_path") is not None
    if inline_present and path_present:
        raise ValueError(
            f"functions[{index}] must provide only one of source_code or source_code_path"
        )
    if path_present:
        conversation = session.get(Conversation, conversation_id)
        if (
            conversation is None
            or conversation.project_id != project_id
            or conversation.user_id != actor_id
        ):
            raise ValueError(f"functions[{index}].source_code_path conversation is not accessible")
        relative = str(spec.get("source_code_path") or "").strip()
        source_path = resolve_session_file(session_workdir(conversation_id), relative)
        if source_path.stat().st_size > _MAX_FILE_BACKED_SOURCE_BYTES:
            raise ValueError(f"functions[{index}].source_code_path exceeds the 1MB source limit")
        try:
            source_code = source_path.read_bytes().decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"functions[{index}].source_code_path must contain UTF-8 text"
            ) from exc
    else:
        # Preserve the historical inline behavior while file-backed source is
        # byte-faithful (including its final newline) for hash verification.
        source_code = str(spec.get("source_code") or "").strip()
    if not source_code.strip():
        field = "source_code_path" if path_present else "source_code"
        raise ValueError(f"functions[{index}].{field} is required")
    return source_code


def _existing_active_function(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    name: str,
    function_id: Any = None,
    index: int = 0,
) -> Function | None:
    """The non-archived function with this name in the project, if any.

    Matches the ``uq_functions_project_name_active`` unique scope so a
    regeneration updates the same row instead of colliding on an INSERT.
    """
    if function_id is not None:
        try:
            parsed_id = uuid.UUID(str(function_id))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"functions[{index}].function_id must be a UUID") from exc
        function = session.get(Function, parsed_id)
        if (
            function is None
            or function.project_id != project_id
            or function.tenant_id != tenant_id
            or function.archived_at is not None
        ):
            raise ValueError(
                f"functions[{index}].function_id does not reference an active function "
                "in this project"
            )
        if function.name != name:
            raise ValueError(f"functions[{index}].name must match function_id's existing name")
        return function
    return session.exec(
        select(Function)
        .where(Function.project_id == project_id)
        .where(Function.tenant_id == tenant_id)
        .where(Function.name == name)
        .where(col(Function.archived_at).is_(None))
    ).first()


def _function_emitter_payload(emitter) -> dict[str, Any]:
    payload: dict[str, Any] = {"kind": emitter.emitter_kind}
    if emitter.user_id is not None:
        payload["user_id"] = str(emitter.user_id)
    if emitter.model_id:
        payload["model_id"] = emitter.model_id
    if emitter.conversation_id is not None:
        payload["conversation_id"] = str(emitter.conversation_id)
    if emitter.tool_name:
        payload["tool_name"] = emitter.tool_name
    if emitter.turn_index is not None:
        payload["turn_index"] = emitter.turn_index
    if emitter.extra:
        payload["extra"] = dict(emitter.extra)
    return payload


def _validate_generated_function_contract(source_code: str, *, index: int) -> None:
    if "getattr(context" in source_code:
        raise ValueError(
            f"functions[{index}].source_code must treat context as a dict; "
            "use context.get('inputs', []) or context['inputs']"
        )
    lowered_source = source_code.lower()
    blocked_markers = (
        "placeholder",
        "todo",
        "stub",
        "add row-filling logic",
        "missing implementation",
        "implement later",
    )
    for marker in blocked_markers:
        if marker in lowered_source:
            raise ValueError(
                f"functions[{index}].source_code must be complete executable "
                f"workflow logic; remove placeholder marker {marker!r}"
            )
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"values", "items", "keys"}
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "inputs"
        ):
            raise ValueError(
                f"functions[{index}].source_code must treat inputs as a list; "
                "iterate context.get('inputs', []) and filter by role or upstream_node_key"
            )
    if "'outputs'" not in source_code and '"outputs"' not in source_code:
        raise ValueError(
            f"functions[{index}].source_code must return a manifest dict with outputs[]"
        )
    if _source_returns_document_blob_output(tree):
        raise ValueError(
            f"functions[{index}].source_code returns generated blob bytes with "
            "asset_kind='document'; use asset_kind='file'. Document assets are "
            "reserved for semantic text ingestion."
        )
    if _source_returns_file_output(tree) and not _source_mentions_key(
        tree,
        "content_base64",
    ):
        raise ValueError(
            f"functions[{index}].source_code returns a file output and "
            "must include outputs[].content_base64"
        )
    if _source_returns_workbook_output(tree):
        required_markers = {
            "load_workbook": "load the attached workbook",
            "BytesIO": "edit workbook bytes in memory",
            "save": "save the modified workbook",
            "b64encode": "return newly encoded workbook bytes",
        }
        for marker, reason in required_markers.items():
            if marker not in source_code:
                raise ValueError(
                    f"functions[{index}].source_code returns a workbook output "
                    f"and must {reason}; missing {marker}"
                )


def _source_returns_file_output(tree: ast.AST) -> bool:
    return _source_returns_asset_kind(tree, "file")


def _source_returns_document_blob_output(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = [_literal_string(key) for key in node.keys]
        values = [_literal_string(value) for value in node.values]
        if "asset_kind" in keys and "document" in values and "content_base64" in keys:
            return True
    return False


def _source_returns_asset_kind(tree: ast.AST, asset_kind: str) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = [_literal_string(key) for key in node.keys]
        values = [_literal_string(value) for value in node.values]
        if "asset_kind" in keys and asset_kind in values:
            return True
    return False


def _source_returns_workbook_output(tree: ast.AST) -> bool:
    workbook_markers = (
        ".xlsx",
        ".xlsm",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel.sheet.macroenabled.12",
    )
    for node in ast.walk(tree):
        value = _literal_string(node)
        if value and any(marker in value for marker in workbook_markers):
            return True
    return False


def _source_mentions_key(tree: ast.AST, key: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == key:
            return True
    return False


def _ensure_package_requests(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    requirements: list[str],
    reason: str = "Requested by generated function",
) -> list[FunctionPackageAccessRequest]:
    requests: list[FunctionPackageAccessRequest] = []
    for requirement in requirements:
        if is_default_approved_package(requirement):
            continue
        package_name, version_specifier = package_requirement_identity(requirement)
        existing = session.exec(
            select(FunctionPackageAccessRequest)
            .where(FunctionPackageAccessRequest.project_id == project_id)
            .where(FunctionPackageAccessRequest.tenant_id == tenant_id)
            .where(FunctionPackageAccessRequest.package_name == package_name)
            .where(FunctionPackageAccessRequest.version_specifier == version_specifier)
            .where(col(FunctionPackageAccessRequest.status).in_(["approved", "requested"]))
        ).first()
        if existing is not None:
            requests.append(existing)
            continue
        request = FunctionPackageAccessRequest(
            tenant_id=tenant_id,
            project_id=project_id,
            package_name=package_name,
            version_specifier=version_specifier,
            status="requested",
            requested_by=actor_id,
            reason=reason,
        )
        session.add(request)
        requests.append(request)
    return requests
