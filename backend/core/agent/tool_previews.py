"""Shared preview builders for the action-dispatch tool families.

Every ``control_*`` tool takes the same shape -- an ``action`` plus a
payload whose keys depend on that action -- so they would otherwise each
reinvent how to describe themselves, and each get it slightly wrong. A
shared builder is what keeps the prompts consistent enough that an
operator learns to read them instead of learning to dismiss them.

The rule these encode: render the values, not the verb. "Update
automation" is what the operator already knows from the tool name. What
they cannot see, and what they are actually being asked to authorise, is
*which* automation and *what* changes.
"""

from __future__ import annotations

import logging
import uuid as _uuid
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import text as _sql_text

from backend.core.agent.permissions import UNGATED, ToolPreview

logger = logging.getLogger(__name__)

# An approval prompt is the one place an operator decides yes or no, and a
# raw UUID tells them nothing: "profile table on ontology_workspace
# 'aaaaaaaa-0000-4000-8000-000000000001'" is a question nobody can answer.
# Every id key here is resolved to the human name of the row it points at,
# so the prompt names the thing the way the operator does.
#
# Table and column are fixed literals from this map, never anything derived
# from tool input, so the lookup cannot be steered into another relation.
_ID_NAME_SOURCES: dict[str, tuple[str, str, str]] = {
    "workspace_id": ("ontology_workspaces", "name", "workspace"),
    "ontology_workspace_id": ("ontology_workspaces", "name", "workspace"),
    "network_workspace_id": ("network_workspaces", "name", "workspace"),
    "document_workspace_id": ("document_workspaces", "name", "workspace"),
    "spreadsheet_workspace_id": ("spreadsheet_workspaces", "name", "workspace"),
    "analysis_workspace_id": ("analysis_workspaces", "name", "workspace"),
    "video_workspace_id": ("video_workspaces", "name", "workspace"),
    "datatable_id": ("data_tables", "display_name", "table"),
    "data_table_id": ("data_tables", "display_name", "table"),
    "table_id": ("data_tables", "display_name", "table"),
    "document_id": ("documents", "title", "document"),
    "entity_id": ("entities", "canonical_name", "entity"),
}

#: Workspace tables tried in order when the key does not say which kind it
#: is. ``workspace_id`` appears on several control tools and means a
#: different table on each.
_WORKSPACE_TABLES: tuple[str, ...] = (
    "ontology_workspaces",
    "network_workspaces",
    "document_workspaces",
    "spreadsheet_workspaces",
    "analysis_workspaces",
    "video_workspaces",
)


def _lookup_name(table: str, column: str, value: str) -> str | None:
    from backend.core.db.session import get_session

    with get_session() as session:
        row = session.exec(  # type: ignore[call-overload]
            _sql_text(f"select {column} from {table} where id = :id").bindparams(id=value)  # noqa: S608
        ).first()
    if row is None:
        return None
    # A textual select yields a Row, which is a sequence but not a tuple.
    name = row[0] if isinstance(row, (tuple, list)) or hasattr(row, "_fields") else row
    if name is None:
        return None
    name = str(name).strip()
    return name or None


def resolve_display_name(key: str, value: Any) -> str | None:
    """The human name for an id-valued input field, when one exists.

    Returns None for anything that is not a resolvable id, so callers fall
    back to the raw value rather than losing information. A lookup failure
    is never fatal: an approval prompt that cannot name a row still has to
    render, and the id is strictly better than an error.
    """

    source = _ID_NAME_SOURCES.get(key)
    if source is None or not isinstance(value, (str, _uuid.UUID)):
        return None
    text_value = str(value).strip()
    try:
        _uuid.UUID(text_value)
    except (ValueError, AttributeError, TypeError):
        return None

    table, column, _label = source
    candidates = (
        [(candidate, "name") for candidate in _WORKSPACE_TABLES]
        if key == "workspace_id"
        else [(table, column)]
    )
    for candidate_table, candidate_column in candidates:
        try:
            name = _lookup_name(candidate_table, candidate_column, text_value)
        except Exception:  # noqa: BLE001
            logger.debug("preview name lookup failed for %s", key, exc_info=True)
            return None
        if name:
            return name
    return None


# Keys that never belong in a prompt: either already shown elsewhere, or
# noise that pushes the meaningful fields out of view.
_SKIP_KEYS = frozenset({"action", "confirm"})

# Checked in order for the thing being acted on. Falls back to the
# workspace kind when a call names nothing, which happens on create.
_TARGET_KEYS: tuple[str, ...] = (
    "display_name",
    "name",
    "label",
    "title",
    "workspace_id",
    "definition_id",
    "operation_id",
    "publication_id",
    "node_key",
)


def render_value(value: Any) -> str:
    """Render every input value without losing content needed for approval."""
    if value is None:
        return "(none)"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{k}={render_value(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple, set)):
        return "[" + ", ".join(render_value(item) for item in value) + "]"
    if value == "":
        return "(empty)"
    return str(value)


def payload_details(
    tool_input: Mapping[str, Any],
    *,
    skip: Iterable[str] = (),
) -> list[tuple[str, str]]:
    """Every meaningful input field, as label/value pairs for the prompt."""
    skipped = _SKIP_KEYS | set(skip)
    details: list[tuple[str, str]] = []
    for key, value in tool_input.items():
        if key in skipped:
            continue
        resolved = resolve_display_name(key, value)
        if resolved is not None:
            # Label by what the row IS, not by the parameter name: the
            # operator is approving work on a table, not on a datatable_id.
            label = _ID_NAME_SOURCES[key][2]
            details.append((label, resolved))
            continue
        details.append((key, render_value(value)))
    return details


def control_target(tool_input: Mapping[str, Any], *, fallback: str) -> str:
    for key in _TARGET_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            # An id key reaching here means the call carried no explicit
            # name, so resolve it rather than showing the operator a UUID.
            return resolve_display_name(key, value) or value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    return fallback


def control_preview(
    tool_input: Mapping[str, Any],
    *,
    workspace_kind: str,
    mutation_kind: str,
    irreversible_actions: Sequence[str] | frozenset[str] = (),
) -> ToolPreview | None:
    """Preview for an ``action``-dispatch control tool.

    Takes the caller's own ``mutation_kind`` rather than a list of read
    actions. Those tools already classify every action, and a second copy
    of that list here would drift the first time an action is added --
    silently, and in the direction of not prompting.

    Anything the caller did not classify as ungated gets a preview, so a
    new action starts out prompting rather than starting out invisible.
    """
    if mutation_kind in UNGATED:
        return None

    action = str(tool_input.get("action") or "").strip()
    target = control_target(tool_input, fallback=workspace_kind)
    verb = action.replace("_", " ") if action else "modify"
    return ToolPreview(
        summary=f"{verb} on {workspace_kind} {target!r}",
        subject=f"{workspace_kind}:{target}",
        details=payload_details(tool_input),
        reversible=not (action and action in set(irreversible_actions)),
    )


def _operation_name(value: Any, display_name: str | None = None) -> str:
    """Prefer a caller-resolved display name over an opaque operation id."""
    if display_name:
        return display_name
    if isinstance(value, str) and value.strip():
        return value.strip()
    return "ontology operation"


def _entity_name(value: Any, display_name: str | None = None) -> str:
    if display_name:
        return display_name
    if isinstance(value, str) and value.strip():
        return value.strip()
    return "selected entity"


def _evidence_details(value: Any) -> list[tuple[str, str]]:
    if not isinstance(value, list):
        return []
    details: list[tuple[str, str]] = []
    for index, ref in enumerate(value, start=1):
        if not isinstance(ref, Mapping):
            continue
        kind = str(ref.get("kind") or "asset")
        identifier = ref.get("id")
        label = str(identifier) if identifier is not None else "unresolved"
        locator = ref.get("locator")
        suffix = f" ({render_value(locator)})" if locator else ""
        details.append((f"Evidence {index}", f"{kind}: {label}{suffix}"))
    return details


def ontology_operation_preview(
    tool_input: Mapping[str, Any],
    *,
    operation_display_name: str | None = None,
    target_display_name: str | None = None,
) -> ToolPreview | None:
    """Describe a governed operation as a business decision.

    The generic control preview is intentionally useful for many tool families,
    but it is too vague for an operation proposal: an operator must see the
    account, decision, route/visit parameters, and evidence before approving.
    """
    operation = _operation_name(tool_input.get("operation_type_id"), operation_display_name)
    target = _entity_name(tool_input.get("target_entity_id"), target_display_name)
    rationale = " ".join(str(tool_input.get("rationale") or "").split())
    parameters = tool_input.get("parameters")
    parameter_text = render_value(parameters) if isinstance(parameters, Mapping) else "(none)"
    decision = rationale or "apply the proposed governed operation and its configured effects"
    summary = f"Propose “{operation}” for {target}: {decision}"
    details: list[tuple[str, str]] = [
        ("Operation", operation),
        ("Target", target),
        ("Decision", decision),
        ("Parameters", parameter_text),
    ]
    details.extend(_evidence_details(tool_input.get("source_refs")))
    return ToolPreview(
        summary=summary,
        subject=f"ontology operation: {operation} → {target}",
        details=details,
        reversible=True,
    )


def ontology_operation_control_preview(
    tool_input: Mapping[str, Any],
    *,
    run_details: Mapping[str, Any] | None = None,
) -> ToolPreview | None:
    """Name the operation and target when approving an existing run."""
    action = str(tool_input.get("action") or "").strip().lower()
    if action == "list":
        return None
    run_id = tool_input.get("operation_run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        return control_preview(
            tool_input,
            workspace_kind="ontology_operation",
            mutation_kind="ontology_operation",
            irreversible_actions=("cancel", "delete"),
        )
    if run_details is None:
        return control_preview(
            tool_input,
            workspace_kind="ontology_operation",
            mutation_kind="ontology_operation",
            irreversible_actions=("cancel", "delete"),
        )
    operation = _operation_name(
        run_details.get("operation_type_id"),
        str(run_details.get("operation_display_name") or "") or None,
    )
    target = _entity_name(
        run_details.get("target_entity_id"),
        str(run_details.get("target_display_name") or "") or None,
    )
    verb = action.capitalize() or "Modify"
    details: list[tuple[str, str]] = [
        ("Action", verb),
        ("Operation", operation),
        ("Target", target),
        ("Parameters", render_value(run_details.get("parameters"))),
    ]
    details.extend(_evidence_details(run_details.get("source_refs")))
    return ToolPreview(
        summary=f"{verb} “{operation}” for {target} using the recorded route and evidence.",
        subject=f"ontology operation: {operation} → {target}",
        details=details,
        reversible=action not in {"cancel", "delete"},
    )
