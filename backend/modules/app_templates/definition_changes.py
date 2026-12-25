"""What a new template version changes in the definitions an install created.

Each template definition is matched across versions by its template id and to
the installer's copy by ``AppTemplateInstall.installed_ids``. Both template
versions are rebound through the install's sockets and their ids remapped to
the installer's, so they compare directly with the installer's copy:

- New in this version, or never installed (it did not fit before): installed
  when it fits now. Otherwise it is listed as needing fit with what it is
  missing, unless the template left it unchanged (the install reported it).
- An operation type the template changed: updated when the installer has not
  changed their copy and the new definition fits; a conflict (keep yours or
  take the template's) when both changed it.
- A function, agent task, pipeline, rule or connector the template changed,
  any definition the template removed, and a copy the installer deleted: listed
  for review with the template's complete definition, never applied.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from backend.modules.app_templates.content import canonical_json
from backend.modules.app_templates.fit import Item
from backend.modules.projects.definition_copy.ids import IdMap
from backend.modules.projects.definition_copy.readers import Asset

Action = Literal["install", "update", "conflict", "needs_fit", "review"]

#: Operation type fields an update writes; its name and target type stay the installer's.
OPERATION_FIELDS = (
    "display_name",
    "description",
    "parameter_schema",
    "allowed_source_states",
    "resulting_state",
    "approval_policy",
    "side_effect_kind",
    "execution_adapter",
    "adapter_config",
    "effect_schema",
)


#: Fields that decide what an action does outside Lodge and who approves it. A
#: template change to any of them is never applied without the installer's answer,
#: even when the installer left the action as installed.
GOVERNED_FIELDS = ("approval_policy", "side_effect_kind", "execution_adapter", "adapter_config")


@dataclass(frozen=True)
class DefinitionChange:
    kind: str
    source_id: uuid.UUID
    #: The installer's name for it, or the template's when it is not installed.
    name: str
    action: Action
    summary: str
    missing: tuple[str, ...]
    #: The installer's copy, for a conflict.
    yours: dict[str, Any] | None
    #: The template's new definition, rebound and remapped for this install.
    template: dict[str, Any] | None
    installed_id: uuid.UUID | None


def classify(
    item: Item,
    base: Item | None,
    *,
    installed_id: uuid.UUID | None,
    exists: bool,
    current: dict[str, Any] | None,
    new_ids: IdMap,
    base_ids: IdMap,
) -> DefinitionChange | None:
    """One template definition of the new version against the base and the installer's copy.

    ``installed_id`` is ``None`` when the install never created it. ``exists`` says
    the installer's copy is still there; ``current`` is that copy, read only for an
    operation type.
    """
    asset = item.asset
    missing = tuple(item.missing)
    if installed_id is None:
        if item.fits:
            return _make(
                asset, "install", f"Adds {asset.kind} {asset.label}.", template=item.payload
            )
        if base is not None and canonical_json(base.payload) == canonical_json(item.payload):
            # Reported when it was installed; the template has not changed it since.
            return None
        return _make(
            asset,
            "needs_fit",
            f"The new {asset.kind} {asset.label} does not fit your types yet.",
            missing=missing,
            template=item.payload,
        )
    if base is None:
        return None
    template = new_ids.remap(item.payload, where=_where(asset))
    base_payload = base_ids.remap(base.payload, where=_where(asset))
    if canonical_json(template) == canonical_json(base_payload):
        return None
    if not exists or current is None:
        summary = (
            f"The template changed {asset.kind} {asset.label}, which you removed. It is not "
            "added back."
            if not exists
            else f"The template changed {asset.kind} {asset.label}. Your copy is unchanged; "
            "apply the change by hand or with the agent."
        )
        return _make(
            asset, "review", summary, missing=missing, template=template, installed_id=installed_id
        )
    name = str(current["name"])
    template["name"] = base_payload["name"] = name
    if canonical_json(current) == canonical_json(template):
        return None
    action: Action
    if template["target_entity_type"] != current["target_entity_type"]:
        action, summary, missing = (
            "review",
            f"The template moved action {name} to another record type. An action's record "
            "type cannot change, so yours is kept.",
            (),
        )
    elif not item.fits:
        action, summary = (
            "needs_fit",
            f"The template changed action {name}, and the new version does not fit your "
            "types yet. Yours is kept.",
        )
    elif canonical_json(current) == canonical_json(base_payload):
        governed = [
            field
            for field in GOVERNED_FIELDS
            if canonical_json(template.get(field)) != canonical_json(current.get(field))
        ]
        if governed:
            action, summary, missing = (
                "conflict",
                f"The template changes how action {name} runs or who approves it "
                f"({', '.join(governed)}). Keep yours or take the template's.",
                (),
            )
        else:
            action, summary, missing = "update", f"Updates action {name}.", ()
    else:
        action, summary, missing = (
            "conflict",
            f"You and the template both changed action {name}.",
            (),
        )
    return _make(
        asset,
        action,
        summary,
        name=name,
        missing=missing,
        yours=current,
        template=template,
        installed_id=installed_id,
    )


def removed(asset: Asset, installed_id: uuid.UUID) -> DefinitionChange:
    return _make(
        asset,
        "review",
        f"The template no longer has {asset.kind} {asset.label}. Your copy is kept.",
        installed_id=installed_id,
    )


def connector_change(
    asset: Asset, base: Asset | None, installed_id: uuid.UUID | None
) -> DefinitionChange | None:
    """Connectors carry no socket names: a new one installs, a changed one is for review."""
    if installed_id is None:
        return _make(
            asset,
            "install",
            f"Adds connector {asset.label}, disconnected until you connect it.",
            template=asset.payload,
        )
    if base is None or canonical_json(base.payload) == canonical_json(asset.payload):
        return None
    return _make(
        asset,
        "review",
        f"The template changed the configuration of connector {asset.label}. Yours is kept.",
        template=asset.payload,
        installed_id=installed_id,
    )


def _make(
    asset: Asset,
    action: Action,
    summary: str,
    *,
    name: str | None = None,
    missing: tuple[str, ...] = (),
    yours: dict[str, Any] | None = None,
    template: dict[str, Any] | None = None,
    installed_id: uuid.UUID | None = None,
) -> DefinitionChange:
    return DefinitionChange(
        kind=asset.kind,
        source_id=asset.source_id,
        name=asset.label if name is None else name,
        action=action,
        summary=summary,
        missing=missing,
        yours=yours,
        template=template,
        installed_id=installed_id,
    )


def _where(asset: Asset) -> str:
    return f"{asset.kind.capitalize()} {asset.label!r}"
