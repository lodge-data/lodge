"""Plan an update of an install to a newer template version. Writes nothing.

The installer reviews the plan as the preview; ``update.execute_update`` carries
out the same plan. The base is the version the install is on
(``AppTemplateInstall.version_id``) and the app as Lodge last wrote it
(``base_app``). The plan merges the app (``app_merge``), decides type changes
(``type_changes``) and definition changes (``definition_changes``), and keeps
the new version's app for this install as the base of the next update.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from functools import cached_property
from typing import Any

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.app_templates import AppTemplate, AppTemplateInstall, AppTemplateVersion
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_templates.app_merge import (
    AppMerge,
    Choice,
    FileResolution,
    merge_app,
)
from backend.modules.app_templates.bindings import (
    InstallBindings,
    resolve_bindings,
)
from backend.modules.app_templates.catalog import (
    installable_template,
    latest_version,
    template_version,
)
from backend.modules.app_templates.content import canonical_json, published_template
from backend.modules.app_templates.definition_changes import (
    DefinitionChange,
    classify,
    connector_change,
    removed,
)
from backend.modules.app_templates.errors import (
    AppTemplateConflict,
    AppTemplateError,
    AppTemplateNotFound,
)
from backend.modules.app_templates.fit import check_items, settle_dependencies
from backend.modules.app_templates.install import (
    app_base,
    app_payload,
    bindings_file,
)
from backend.modules.app_templates.plan import InstallPlan
from backend.modules.app_templates.sockets import (
    read_target_ontology,
    template_ontology,
)
from backend.modules.app_templates.type_changes import (
    TypeChange,
    TypeKind,
    TypePatch,
    plan_type_changes,
)
from backend.modules.app_templates.update_ids import (
    base_ids,
    creates_plan,
    existing_ids,
    operation_names,
    update_ids,
)
from backend.modules.app_templates.update_sockets import (
    base_request,
    choices_after,
    new_socket_listing,
    socket_matches,
    update_request,
)
from backend.modules.projects.definition_copy import DefinitionCopyError
from backend.modules.projects.definition_copy.ids import IdMap
from backend.modules.projects.definition_copy.readers import (
    Asset,
    read_entity_types,
    read_operation_types,
    read_relationship_types,
)
from backend.modules.projects.definition_copy.template import Template


@dataclass(frozen=True)
class UpdateResolutions:
    """The installer's answer to every conflict of the preview."""

    files: dict[str, FileResolution] = field(default_factory=dict)
    dependencies: dict[str, Choice] = field(default_factory=dict)
    definitions: dict[uuid.UUID, Choice] = field(default_factory=dict)


@dataclass
class UpdatePlan:
    install: AppTemplateInstall
    template_row: AppTemplate
    base: AppTemplateVersion
    new: AppTemplateVersion
    target: Project
    app: AppWorkspace
    #: Sockets new in this version, as the store lists them, with suggestions.
    new_sockets: dict[str, list[dict[str, Any]]]
    #: New sockets the request has not answered yet; the plan treats them as skipped.
    unanswered: list[str]
    #: The install's socket answers after the update, in the request's form.
    choices: dict[str, dict[str, dict[str, Any]]]
    type_changes: list[TypeChange]
    definitions: list[DefinitionChange]
    app_merge: AppMerge
    #: What the update creates, as an install plan of only those definitions.
    creates: InstallPlan
    ids: IdMap
    #: The new version's app for this install: the base of the next update.
    theirs_app: dict[str, Any]
    type_patches: list[TypePatch]
    digest: str = ""

    def conflicts(self) -> int:
        return (
            len(self.app_merge.file_conflicts())
            + len(self.app_merge.dependency_conflicts())
            + sum(1 for change in self.definitions if change.action == "conflict")
        )

    @cached_property
    def preview(self) -> dict[str, Any]:
        """Everything the installer reviews, complete; the digest covers all of it."""
        return {
            "install_id": str(self.install.id),
            "template_id": str(self.template_row.id),
            "template_name": self.template_row.name,
            "app_workspace_id": str(self.app.id),
            "app_name": self.app.name,
            "from_version": self.base.version,
            "to_version": self.new.version,
            "app_revision": self.app.revision,
            "new_sockets": self.new_sockets,
            "unanswered": list(self.unanswered),
            "type_changes": [asdict(change) for change in self.type_changes],
            "definitions": [jsonable(asdict(change)) for change in self.definitions],
            "files": [asdict(change) for change in self.app_merge.files],
            "dependencies": [asdict(change) for change in self.app_merge.dependencies],
            "source_directories": list(self.app_merge.source_directories),
            "conflicts": self.conflicts(),
        }


def takes_template(change: DefinitionChange, answers: Mapping[uuid.UUID, Choice]) -> bool:
    """Whether the update writes the template's definition over the installer's copy:
    an update the installer did not touch, or a conflict answered with the template's."""
    return change.action == "update" or (
        change.action == "conflict" and answers.get(change.source_id) == "template"
    )


def jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def install_version(session: Session, install: AppTemplateInstall) -> AppTemplateVersion | None:
    if install.version_id is None:
        return None
    with tenant_scope(None):
        return session.get(AppTemplateVersion, install.version_id)


def plan_update(
    session: Session,
    *,
    install: AppTemplateInstall,
    target: Project,
    to_version: int | None,
    answers: InstallBindings,
) -> UpdatePlan:
    """The update of ``install`` to ``to_version`` (the latest when ``None``). Writes nothing."""
    if install.template_id is None:
        raise AppTemplateNotFound("The template this app came from was deleted.")
    template_row = installable_template(session, install.template_id, target)
    base = install_version(session, install)
    if base is None:
        raise AppTemplateNotFound("The version this app was installed from no longer exists.")
    new = (
        latest_version(session, template_row)
        if to_version is None
        else template_version(session, template_row, to_version)
    )
    if new.version <= base.version:
        raise AppTemplateError(
            f"This app is on version {base.version} of {template_row.name!r}; "
            f"choose a later version than {new.version}."
        )
    app = (
        session.get(AppWorkspace, install.app_workspace_id)
        if install.app_workspace_id is not None
        else None
    )
    if app is None or app.archived_at is not None or app.project_id != target.id:
        raise AppTemplateNotFound("The installed app no longer exists.")
    base_t = published_template(base, template_row.project_id)
    new_t = published_template(new, template_row.project_id)
    try:
        with tenant_scope(target.tenant_id), selected_branch_scope(None):
            return _plan(
                session, install, template_row, base, new, base_t, new_t, target, app, answers
            )
    except DefinitionCopyError as exc:
        raise AppTemplateConflict(str(exc)) from exc


def _plan(
    session: Session,
    install: AppTemplateInstall,
    template_row: AppTemplate,
    base: AppTemplateVersion,
    new: AppTemplateVersion,
    base_t: Template,
    new_t: Template,
    target: Project,
    app: AppWorkspace,
    answers: InstallBindings,
) -> UpdatePlan:
    target_ontology = read_target_ontology(session, target.id)
    current_types: dict[TypeKind, dict[str, Asset]] = {
        "entity type": {asset.label: asset for asset in read_entity_types(session, target.id)},
        "relationship type": {
            asset.label: asset
            for asset in read_relationship_types(session, target.id, defer_problems=True)
        },
    }
    sockets, gone_types, removed_sockets, fresh = socket_matches(
        install, base_t, new_t, target_ontology
    )
    types = plan_type_changes(sockets, removed_sockets, current_types, target_ontology)
    type_changes = [*gone_types, *types.changes]
    established = {socket.new.payload["name"]: socket for socket in sockets}

    new_ontology = template_ontology(new_t.entity_types, new_t.relationship_types)
    new_sockets = new_socket_listing(new_ontology, types.ontology, established, fresh)
    unknown = sorted(
        {*answers.entity_types, *answers.relationship_types}
        - {asset.payload["name"] for asset in fresh}
    )
    if unknown:
        raise AppTemplateError(
            "Only sockets new in this version take an answer; "
            + ", ".join(repr(name) for name in unknown)
            + " already have one."
        )
    request, unanswered = update_request(established, fresh, answers)
    bindings = resolve_bindings(
        new_ontology, types.ontology, request, established=frozenset(established)
    )
    items = check_items(new_t, new_ontology, bindings)
    dropped = settle_dependencies(items, new_t, bindings)

    base_ontology = template_ontology(base_t.entity_types, base_t.relationship_types)
    base_bindings = resolve_bindings(
        base_ontology,
        target_ontology,
        base_request(sockets, removed_sockets, base_t),
        established=frozenset(base_ontology.entity_types)
        | frozenset(base_ontology.relationship_types),
    )
    base_items = {
        item.asset.source_id: item for item in check_items(base_t, base_ontology, base_bindings)
    }

    installed = {uuid.UUID(key): uuid.UUID(value) for key, value in install.installed_ids.items()}
    existing = existing_ids(session, target.id)
    current_operations = {
        asset.source_id: asset.payload for asset in read_operation_types(session, target.id)
    }
    base_connectors = {asset.source_id: asset for asset in base_t.connectors}
    to_install = [item for item in items if item.fits and (item.asset.source_id not in installed)]
    new_connectors = [asset for asset in new_t.connectors if asset.source_id not in installed]
    creates = creates_plan(
        template_row, new, target, new_t, bindings, to_install, new_connectors, dropped, session
    )
    ids = update_ids(install, new_t, creates, installed)
    base_id_map = base_ids(install, base_t, base_bindings, installed, target.id)

    definitions: list[DefinitionChange] = []
    for item in items:
        installed_id = installed.get(item.asset.source_id)
        change = classify(
            item,
            base_items.get(item.asset.source_id),
            installed_id=installed_id,
            exists=installed_id is not None and installed_id in existing,
            current=current_operations.get(installed_id) if installed_id else None,
            new_ids=ids,
            base_ids=base_id_map,
        )
        if change is not None:
            definitions.append(change)
    for asset in new_t.connectors:
        change = connector_change(
            asset, base_connectors.get(asset.source_id), installed.get(asset.source_id)
        )
        if change is not None:
            definitions.append(change)
    still_in_template = {item.asset.source_id for item in items} | {
        asset.source_id for asset in new_t.connectors
    }
    base_assets = [item.asset for item in base_items.values()] + list(base_connectors.values())
    definitions += [
        removed(asset, installed[asset.source_id])
        for asset in base_assets
        if asset.source_id not in still_in_template and asset.source_id in installed
    ]

    operations = operation_names(new_t, installed, current_operations, creates)
    theirs = app_payload(creates, ids, bindings_file(creates, operations, install.installed_at))
    theirs_app = {
        "source_files": theirs["source_files"],
        "source_directories": theirs["source_directories"],
        "dependencies": theirs["dependencies"],
    }
    app_merge = merge_app(
        install.base_app, app_base(app), theirs_app, theirs_label=f"template v{new.version}"
    )
    plan = UpdatePlan(
        install=install,
        template_row=template_row,
        base=base,
        new=new,
        target=target,
        app=app,
        new_sockets=new_sockets,
        unanswered=unanswered,
        choices=choices_after(install, sockets, bindings, fresh),
        type_changes=type_changes,
        definitions=definitions,
        app_merge=app_merge,
        creates=creates,
        ids=ids,
        theirs_app=theirs_app,
        type_patches=types.patches,
    )
    plan.digest = hashlib.sha256(canonical_json(plan.preview).encode()).hexdigest()
    return plan
