"""Ids and names for an update: how both template versions map to the installer's rows.

Everything the install created keeps its id (``installed_ids``); bound sockets
map to the installer's types; what the update creates gets an id derived from
the install, the version and the template id, so the preview and the update
name the same ids; everything else maps to the nil UUID.
"""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any

from sqlmodel import Session

from backend.models.app_templates import AppTemplate, AppTemplateInstall, AppTemplateVersion
from backend.models.projects.projects import Project
from backend.modules.app_templates.bindings import (
    Bindings,
)
from backend.modules.app_templates.fit import Item
from backend.modules.app_templates.install import (
    bind_existing_types,
)
from backend.modules.app_templates.naming import installed_names, taken_names
from backend.modules.app_templates.plan import InstallPlan
from backend.modules.projects.definition_copy.ids import IdMap
from backend.modules.projects.definition_copy.readers import (
    Asset,
    read_agent_tasks,
    read_connectors,
    read_functions,
    read_operation_types,
    read_pipelines,
    read_rules,
)
from backend.modules.projects.definition_copy.template import Template


def existing_ids(session: Session, project_id: uuid.UUID) -> set[uuid.UUID]:
    """Ids of the installer's live definitions of every kind an install creates."""
    assets = [
        *read_functions(session, project_id),
        *read_agent_tasks(session, project_id),
        *read_pipelines(session, project_id, False, defer_problems=True),
        *read_operation_types(session, project_id),
        *read_rules(session, project_id),
        *read_connectors(session, project_id),
    ]
    return {asset.source_id for asset in assets}


def creates_plan(
    template_row: AppTemplate,
    new: AppTemplateVersion,
    target: Project,
    new_t: Template,
    bindings: Bindings,
    to_install: list[Item],
    new_connectors: list[Asset],
    dropped: dict[uuid.UUID, list[str]],
    session: Session,
) -> InstallPlan:
    """An install plan holding only what the update creates."""
    names = installed_names(to_install, taken_names(session, target.id))
    creating = dataclasses.replace(
        new_t,
        tables=[],
        transforms=[],
        mappings=[],
        models=[],
        model_versions=[],
        connectors=new_connectors,
    )
    return InstallPlan(
        template_row=template_row,
        version=new,
        target=target,
        template=creating,
        bindings=bindings,
        items=to_install,
        names=names,
        dropped_references=dropped,
    )


def _reserved(
    install: AppTemplateInstall, new: AppTemplateVersion, source_id: uuid.UUID
) -> uuid.UUID:
    """The id the update creates a definition with: the same in the preview and the update."""
    return uuid.uuid5(install.id, f"{new.id}:{source_id}")


def update_ids(
    install: AppTemplateInstall,
    new_t: Template,
    creates: InstallPlan,
    installed: dict[uuid.UUID, uuid.UUID],
) -> IdMap:
    """New version ids -> the installer's: bound types, what exists, what the update creates."""
    ids = IdMap(new_t, creates.target.id)
    bind_existing_types(creates, ids)
    _add_installed(ids, new_t, install, installed)
    for item in creates.items:
        ids.add(item.asset.source_id, _reserved(install, creates.version, item.asset.source_id))
    for asset in [
        *creates.added_entity_types(),
        *creates.added_relationship_types(),
        *creates.template.connectors,
    ]:
        ids.add(asset.source_id, _reserved(install, creates.version, asset.source_id))
    _drop_the_rest(ids, new_t)
    return ids


def _add_installed(
    ids: IdMap,
    template: Template,
    install: AppTemplateInstall,
    installed: dict[uuid.UUID, uuid.UUID],
) -> None:
    """Map what the install created, and the template's app to the installed app."""
    for source_id, installed_id in installed.items():
        if source_id in ids.copyable:
            ids.add(source_id, installed_id)
    if install.app_workspace_id is not None:
        for asset in template.apps:
            ids.add(asset.source_id, install.app_workspace_id)


def _drop_the_rest(ids: IdMap, template: Template) -> None:
    for asset in template.all_assets():
        if asset.source_id not in ids.created:
            ids.drop(asset.source_id)


def base_ids(
    install: AppTemplateInstall,
    base_t: Template,
    base_bindings: Bindings,
    installed: dict[uuid.UUID, uuid.UUID],
    target_id: uuid.UUID,
) -> IdMap:
    ids = IdMap(base_t, target_id)
    for assets, names, shapes in (
        (base_t.entity_types, base_bindings.entity_types, base_bindings.resolved.entity_types),
        (
            base_t.relationship_types,
            base_bindings.relationship_types,
            base_bindings.resolved.relationship_types,
        ),
    ):
        for asset in assets:
            bound = names.get(asset.payload["name"])
            if bound is not None and bound in shapes:
                ids.add(asset.source_id, shapes[bound].id)
    _add_installed(ids, base_t, install, installed)
    _drop_the_rest(ids, base_t)
    return ids


def operation_names(
    new_t: Template,
    installed: dict[uuid.UUID, uuid.UUID],
    current_operations: dict[uuid.UUID, dict[str, Any]],
    creates: InstallPlan,
) -> dict[str, str | None]:
    """Template operation name -> the installer's name for it after the update."""
    names: dict[str, str | None] = {}
    creating = {item.asset.source_id for item in creates.items}
    for asset in new_t.operation_types:
        installed_id = installed.get(asset.source_id)
        if installed_id is not None and installed_id in current_operations:
            names[asset.payload["name"]] = str(current_operations[installed_id]["name"])
        elif asset.source_id in creating:
            names[asset.payload["name"]] = creates.names.get(asset.source_id, asset.payload["name"])
        else:
            names[asset.payload["name"]] = None
    return names
