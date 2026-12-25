"""Snapshot summarizers for workspace capabilities."""

from __future__ import annotations


def _summarize_network(state: dict) -> str:
    panes = state.get("panes") if isinstance(state, dict) else None
    graphs = state.get("graphs") if isinstance(state, dict) else None
    entity_types = state.get("entity_types") if isinstance(state, dict) else None
    parts: list[str] = []
    if isinstance(panes, list):
        parts.append(f"{len(panes)} pane{'s' if len(panes) != 1 else ''}")
    if isinstance(graphs, list):
        parts.append(f"{len(graphs)} graph{'s' if len(graphs) != 1 else ''}")
    if isinstance(entity_types, (list, tuple, set)):
        parts.append(f"{len(entity_types)} entity types")
    return ", ".join(parts) if parts else "single pane"


def _summarize_document_workspace(state: dict) -> str:
    if not isinstance(state, dict):
        return "no state yet"
    docs = state.get("documents") or state.get("docs")
    parts: list[str] = []
    if isinstance(docs, list):
        parts.append(f"{len(docs)} doc{'s' if len(docs) != 1 else ''}")
    if state.get("source_document_id"):
        parts.append("with source")
    return ", ".join(parts) if parts else "empty"


def _summarize_transform(state: dict) -> str:
    if not isinstance(state, dict):
        return "no state yet"
    kind = state.get("transform_kind")
    version = state.get("version")
    name = state.get("transform_name")
    parts: list[str] = []
    if kind:
        parts.append(str(kind))
    if version is not None:
        parts.append(f"v{version}")
    if name:
        parts.append(str(name))
    return " ".join(parts) if parts else "transform"


def _summarize_workflow_automation(state: dict) -> str:
    if not isinstance(state, dict):
        return "no state yet"
    nodes = state.get("nodes")
    triggers = state.get("triggers")
    name = state.get("name") or state.get("definition_name")
    parts: list[str] = []
    if name:
        parts.append(str(name))
    if isinstance(nodes, list):
        parts.append(f"{len(nodes)} node{'s' if len(nodes) != 1 else ''}")
    if isinstance(triggers, list):
        parts.append(f"{len(triggers)} trigger{'s' if len(triggers) != 1 else ''}")
    return ", ".join(parts) if parts else "pipeline"


def _summarize_spreadsheet(state: dict) -> str:
    if not isinstance(state, dict):
        return "no state yet"
    sheet = state.get("active_sheet_id") or state.get("activeSheetId")
    selection = state.get("selection")
    parts: list[str] = []
    if sheet:
        parts.append(f"sheet={sheet}")
    if isinstance(selection, dict):
        parts.append("has selection")
    if state.get("data_source_id") or state.get("dataSourceId"):
        parts.append("bound")
    return ", ".join(parts) if parts else "blank workbook"


def _summarize_ontology_workspace(state: dict) -> str:
    """One line describing where the operator is in the Studio.

    Covers the operate-side keys (selected object, selected action) that came
    from the retired Operations workspace as well as the build-side section,
    because one workspace now carries both.
    """
    if not isinstance(state, dict):
        return "no state yet"
    section = state.get("active_section") or state.get("activeSection")
    errors = state.get("validation_errors")
    selected_object = state.get("selected_object") or state.get("selectedObject")
    selected_action = state.get("selected_action") or state.get("selectedAction")
    parts: list[str] = []
    if section:
        parts.append(f"section={section}")
    if selected_object:
        parts.append(f"object={selected_object}")
    if selected_action:
        parts.append(f"action={selected_action}")
    if isinstance(errors, int) and errors > 0:
        parts.append(f"{errors} schema errors")
    return ", ".join(parts) if parts else "data map"


__all__ = [
    "_summarize_document_workspace",
    "_summarize_network",
    "_summarize_ontology_workspace",
    "_summarize_spreadsheet",
    "_summarize_transform",
    "_summarize_workflow_automation",
]
