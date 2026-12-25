"""Remap every id a template's copied content names, refusing ids outside it.

Ids are found as UUID text anywhere in a definition's JSON or an app's
source, so a reference cannot hide in a free-form config key. An id that is
neither part of the copy nor the template project itself refuses the whole
copy, so a copied project never points into another tenant.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable
from typing import Any

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.transforms.storage import Transform
from backend.modules.projects.definition_copy.errors import DefinitionCopyError
from backend.modules.projects.definition_copy.template import Asset, Template

UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
#: The all-zero UUID names no row; source code uses it as a placeholder value.
NIL_UUID = uuid.UUID(int=0)


class IdMap:
    """Template id -> copied id. Every other id in copied content refuses the copy.

    A dropped template id (a definition the copy leaves out) remaps to the nil UUID.
    """

    def __init__(self, template: Template, target_project_id: uuid.UUID) -> None:
        self.copyable: dict[uuid.UUID, Asset] = {
            asset.source_id: asset for asset in template.all_assets()
        }
        self.created: dict[uuid.UUID, uuid.UUID] = {template.project_id: target_project_id}
        self.dropped: set[uuid.UUID] = set()

    def add(self, source_id: uuid.UUID, copy_id: uuid.UUID) -> None:
        self.created[source_id] = copy_id

    def reserve(self, source_ids: Iterable[uuid.UUID]) -> None:
        """Choose each copy's id before it is created, so earlier content can name it.

        The kind's creator then creates the row with ``created[source_id]`` as its id.
        """
        for source_id in source_ids:
            self.created[source_id] = uuid.uuid4()

    def drop(self, source_id: uuid.UUID) -> None:
        """Leave a template definition out: content naming it gets the nil UUID."""
        self.dropped.add(source_id)

    def foreign_ids(self, value: Any) -> set[uuid.UUID]:
        return {
            item
            for item in uuids_in_value(value)
            if item not in self.copyable and item not in self.created
        }

    def remap(self, value: Any, *, where: str) -> Any:
        def replace_text(text: str) -> str:
            return UUID_RE.sub(lambda match: str(self._copy_of(match.group(0), where)), text)

        return map_strings(value, replace_text)

    def _copy_of(self, text: str, where: str) -> uuid.UUID:
        source_id = uuid.UUID(text)
        if source_id == NIL_UUID:
            return source_id
        if source_id in self.dropped:
            return NIL_UUID
        copy_id = self.created.get(source_id)
        if copy_id is not None:
            return copy_id
        if source_id in self.copyable:
            asset = self.copyable[source_id]
            raise DefinitionCopyError(
                f"{where} refers to {asset.kind} {asset.label!r}, which the copy creates "
                "later. Move that reference out of this definition in the template."
            )
        raise DefinitionCopyError(
            f"{where} refers to {source_id}, which is not part of the template."
        )


def uuids_in(text: str) -> set[uuid.UUID]:
    return {uuid.UUID(match) for match in UUID_RE.findall(text)} - {NIL_UUID}


def uuids_in_value(value: Any) -> set[uuid.UUID]:
    """Every UUID written in any string, key or value, of a JSON-shaped value."""
    found: set[uuid.UUID] = set()
    walk_strings(value, lambda text: found.update(uuids_in(text)))
    return found


def walk_strings(value: Any, visit: Callable[[str], None]) -> None:
    if isinstance(value, str):
        visit(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            walk_strings(key, visit)
            walk_strings(item, visit)
    elif isinstance(value, (list, tuple)):
        for item in value:
            walk_strings(item, visit)


def map_strings(value: Any, transform: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return transform(value)
    if isinstance(value, dict):
        return {
            map_strings(key, transform): map_strings(item, transform) for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [map_strings(item, transform) for item in value]
    return value


def forget_history_references(template: Template, ids: IdMap) -> None:
    """Clear the copied fields that only record where the template's rows came from.

    A table's ``source_filename`` names what its rows were last loaded from,
    such as ``transform:<id>`` or ``model-run-<id>.parquet``; one naming a run
    or a retired asset is history the copy does not have. A transform's
    output table that the copy does not create is left unset, so the copied
    transform's first run creates its table, as a new transform's does.
    """
    for table in template.tables:
        if ids.foreign_ids(table.payload["source_filename"] or ""):
            table.payload["source_filename"] = None
    for transform in template.transforms:
        if ids.foreign_ids(transform.payload["output_asset_id"] or ""):
            transform.payload["output_asset_kind"] = None
            transform.payload["output_asset_id"] = None


def foreign_reference_problems(session: Session, template: Template, ids: IdMap) -> list[str]:
    """One readable line per id a template definition names outside the template."""
    problems: list[str] = []
    for asset in template.all_assets():
        foreign = ids.foreign_ids(asset.payload)
        for foreign_id in sorted(foreign, key=str):
            problems.append(
                f"{asset.kind} {asset.label!r} refers to "
                f"{_describe_foreign(session, foreign_id, template.tenant_id)} ({foreign_id})"
            )
    return problems


def refuse_foreign_references(session: Session, template: Template, ids: IdMap) -> None:
    problems = foreign_reference_problems(session, template, ids)
    if problems:
        raise DefinitionCopyError(
            "The template refers to things that are not part of its definition, so it "
            "cannot be copied: " + "; ".join(problems) + "."
        )


_FOREIGN_KINDS: tuple[tuple[type, str], ...] = (
    (ConnectorConfig, "a connector"),
    (Document, "a document"),
    (Entity, "an entity record"),
    (Transform, "a transform"),
)


def _describe_foreign(session: Session, foreign_id: uuid.UUID, tenant_id: uuid.UUID | None) -> str:
    if tenant_id is not None and foreign_id == tenant_id:
        return "the template's tenant"
    with tenant_scope(tenant_id):
        for model, label in _FOREIGN_KINDS:
            if session.get(model, foreign_id) is not None:
                return label
    return "an object outside the template"
