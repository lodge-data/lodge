"""Plan an install before writing anything: bindings, fit, names and what gets created.

``plan_install`` reads the published template and the target, validates the installer's
answers, decides which definitions fit, settles their dependencies and
chooses installed names. Nothing is written, so the caller can check the
create capability of every kind the plan creates before ``execute_install``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.app_templates import AppTemplate, AppTemplateVersion
from backend.models.projects.projects import Project
from backend.modules.app_templates.bindings import Bindings, InstallBindings, resolve_bindings
from backend.modules.app_templates.catalog import latest_version
from backend.modules.app_templates.content import published_template
from backend.modules.app_templates.errors import AppTemplateError
from backend.modules.app_templates.fit import Item, check_items, settle_dependencies
from backend.modules.app_templates.naming import installed_names, taken_names
from backend.modules.app_templates.sockets import read_target_ontology, template_ontology
from backend.modules.projects.definition_copy.readers import Asset
from backend.modules.projects.definition_copy.template import Template

#: Report key per item kind, in the spec's creation order.
CREATED_KEYS = {
    "entity type": "entity_types",
    "relationship type": "relationship_types",
    "function": "functions",
    "agent task": "agent_tasks",
    "connector": "connectors",
    "pipeline": "pipelines",
    "operation type": "operation_types",
    "rule": "rules",
    "app": "apps",
}


@dataclass
class InstallPlan:
    template_row: AppTemplate
    #: The version installed: the listing's latest when the plan was made.
    version: AppTemplateVersion
    target: Project
    template: Template
    bindings: Bindings
    items: list[Item]
    #: Installed name of each named item that fits, by template id.
    names: dict[uuid.UUID, str]
    #: For the app and each connector: template definitions they name that did not install.
    dropped_references: dict[uuid.UUID, list[str]]

    @property
    def app(self) -> Asset:
        return self.template.apps[0]

    def installed(self, kind: str) -> list[Item]:
        return [item for item in self.items if item.asset.kind == kind and item.fits]

    def needs_fit(self) -> list[Item]:
        return [item for item in self.items if not item.fits]

    def added_entity_types(self) -> list[Asset]:
        return [
            asset
            for asset in self.template.entity_types
            if asset.payload["name"] in self.bindings.added_entity_types
        ]

    def added_relationship_types(self) -> list[Asset]:
        return [
            asset
            for asset in self.template.relationship_types
            if asset.payload["name"] in self.bindings.added_relationship_types
        ]

    def not_installed(self) -> list[Asset]:
        """Template definitions the install leaves out: skipped sockets and what did not fit."""
        return [
            *(
                asset
                for asset in self.template.entity_types
                if self.bindings.entity_types[asset.payload["name"]] is None
            ),
            *(
                asset
                for asset in self.template.relationship_types
                if self.bindings.relationship_types[asset.payload["name"]] is None
            ),
            *(item.asset for item in self.needs_fit()),
        ]

    def created_counts(self) -> dict[str, int]:
        """What the install creates, per report key, only kinds it creates."""
        counts = {
            "entity type": len(self.added_entity_types()),
            "relationship type": len(self.added_relationship_types()),
            "connector": len(self.template.connectors),
            "app": len(self.template.apps),
        }
        for item in self.items:
            if item.fits:
                counts[item.asset.kind] = counts.get(item.asset.kind, 0) + 1
        return {CREATED_KEYS[kind]: counts[kind] for kind in CREATED_KEYS if counts.get(kind)}

    def operation_names(self) -> dict[str, str | None]:
        """Template operation name -> installed name, ``None`` when it did not fit."""
        return {
            item.asset.payload["name"]: self.names.get(item.asset.source_id)
            for item in self.items
            if item.asset.kind == "operation type"
        }


def plan_install(
    session: Session,
    *,
    template_row: AppTemplate,
    target: Project,
    request: InstallBindings,
) -> InstallPlan:
    if template_row.project_id == target.id:
        raise AppTemplateError("A template cannot be installed into its own project.")
    version = latest_version(session, template_row)
    template = published_template(version, template_row.project_id)
    ontology = template_ontology(template.entity_types, template.relationship_types)
    with tenant_scope(target.tenant_id), selected_branch_scope(None):
        target_ontology = read_target_ontology(session, target.id)
        taken = taken_names(session, target.id)
    bindings = resolve_bindings(ontology, target_ontology, request)
    items = check_items(template, ontology, bindings)
    dropped = settle_dependencies(items, template, bindings)
    names = installed_names((item for item in items if item.fits), taken)
    return InstallPlan(
        template_row=template_row,
        version=version,
        target=target,
        template=template,
        bindings=bindings,
        items=items,
        names=names,
        dropped_references=dropped,
    )


def describe_item(item: Item) -> dict[str, Any]:
    """A ``needs_fit`` entry: the template definition, complete, with what it lacks."""
    return {
        "kind": item.asset.kind,
        "name": item.asset.label,
        "missing": list(item.missing),
        "definition": item.asset.payload,
    }
