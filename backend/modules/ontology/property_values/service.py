"""Sync typed property-value rows from the JSONB display model.

One idempotent function per target derives the FULL typed row set from the
target's current ``properties`` JSONB: upserts changed rows, deletes rows
whose key vanished. Deterministic, so the same function is the extraction
write hook, the entity-merge re-sync, the rebind hook, and the backfill.

Typing comes from the project's canonical property definitions
(``ontology_property_definitions``); keys without a canonical definition are
still visible in the JSONB display model but get NO typed row - typed
filtering is the curated surface.
"""

from __future__ import annotations

import re as _re
import uuid
from typing import Any, Callable, Iterable, Mapping, cast

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
)
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import (
    PROPERTY_VALUE_TARGET_ENTITY,
    PROPERTY_VALUE_TARGET_RELATIONSHIP,
    OntologyPropertyValue,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_types.time_binding import (
    sync_entity_valid_windows,
    time_bindings_for_project,
)
from backend.modules.ontology.geo.bindings import GeoBinding, geo_bindings_for_project
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities
from backend.modules.ontology.property_values.bulk_writes import (
    _STRICT_NUMBER_MAX_LENGTH,
    _STRICT_NUMBER_SQL_RE,
    new_entities_require_canonical_property_parser,
    parallel_insert_values_for_new_entities,
)
from backend.modules.ontology.property_values.definitions import (
    PropertyDefinition,
    property_definitions_for_project,
)
from backend.modules.ontology.property_values.parsing import (
    numeric_storage_value,
    parse_property_value,
)
from backend.modules.permissions.data_access.property_values import own_protected_values

#: Python mirror of the SQL strict-number lane's predicate (POSIX and Python
#: regex agree on this character-class-only pattern).
_STRICT_NUMBER_PY_RE = _re.compile(_STRICT_NUMBER_SQL_RE)

_ASSET_KINDS = {
    PROPERTY_VALUE_TARGET_ENTITY: AssetKind.ENTITY,
    PROPERTY_VALUE_TARGET_RELATIONSHIP: AssetKind.RELATIONSHIP,
}


def sync_entity_property_values(
    session: Session,
    entity: Entity,
    *,
    definitions_by_name: Mapping[str, PropertyDefinition] | None = None,
    bindings_by_type: Mapping[str, GeoBinding] | None = None,
) -> int:
    """Re-derive one entity's typed rows AND its geographic placement.

    Placement hangs off this function rather than the shared
    ``_sync_target_property_values`` because placement needs the ``Entity``
    itself: the binding is declared per ``entity_type``, and an archived entity
    comes off the map. The shared helper has neither, and also serves
    relationships, which have no position.

    This is the hottest caller of the placement writer -- it runs on every
    entity create and every merge -- and it hands over exactly one entity. That
    is why ``sync_geo_positions_for_entities`` never reads placement rows: a
    "does a placement row already exist" select here is one extra round trip
    per entity, which on a national-scale ingest is one extra round trip per
    facility. It upserts instead, and reads only the location history of a type
    that keeps one.

    Marks the affected properties' cached facet rows dirty when this write
    lands on Main (see ``facet_summary.py``'s module docstring's writer
    list) -- this is the single-target write path most other Main writers
    (entity profile edits, ownership changes, geo/region resync, the
    ``property_writeback`` pipeline node, identity-resolution run resets,
    registry entity creation, extraction) go through, so hooking it here
    covers them without touching each caller.
    """

    changed_names: set[str] = set()
    changed = _sync_target_property_values(
        session,
        target_kind=PROPERTY_VALUE_TARGET_ENTITY,
        target_column=OntologyPropertyValue.entity_id,
        target_id=entity.id,
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
        properties=entity.properties or {},
        definitions_by_name=definitions_by_name,
        changed_names=changed_names,
    )
    _dirty_mark_facet_summary_on_main(session, entity, entity.project_id, changed_names)
    if bindings_by_type is None:
        bindings_by_type = geo_bindings_for_project(
            session,
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
        )
    sync_geo_positions_for_entities(
        session,
        [entity],
        bindings_by_type=bindings_by_type,
    )
    _sync_valid_windows(session, [entity], project_id=entity.project_id, tenant_id=entity.tenant_id)
    return changed


def _sync_valid_windows(
    session: Session,
    entities: list[Entity],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    """The valid-time twin of the placement sync: derive each entity's window
    from its type's ``time_binding``. One cached read per session; a project
    with no timed type does nothing here."""

    time_bindings = time_bindings_for_project(session, project_id=project_id, tenant_id=tenant_id)
    if not time_bindings:
        return
    if sync_entity_valid_windows(entities, bindings_by_type=time_bindings):
        session.add_all(entities)


def sync_relationship_property_values(
    session: Session,
    relationship: EntityRelationship,
    *,
    definitions_by_name: Mapping[str, PropertyDefinition] | None = None,
) -> int:
    """See ``sync_entity_property_values``'s docstring for the dirty-marking hook."""

    changed_names: set[str] = set()
    changed = _sync_target_property_values(
        session,
        target_kind=PROPERTY_VALUE_TARGET_RELATIONSHIP,
        target_column=OntologyPropertyValue.relationship_id,
        target_id=relationship.id,
        tenant_id=relationship.tenant_id,
        project_id=relationship.project_id,
        properties=relationship.properties or {},
        definitions_by_name=definitions_by_name,
        changed_names=changed_names,
    )
    _dirty_mark_facet_summary_on_main(session, relationship, relationship.project_id, changed_names)
    return changed


def _dirty_mark_facet_summary_on_main(
    session: Session, row: Any, project_id: uuid.UUID, changed_names: set[str]
) -> None:
    """Schedule ``changed_names``' cached facet rows dirty, Main writes only.

    A branch's property-value writes are invisible to this cache by
    construction (Main-only, see ``facet_summary.py``), so a branch write
    marking anything dirty would be pure overhead -- worse, it would mark
    rows dirty for no write Main will ever see reflected, needlessly
    forcing a rescan a Main-scoped refresh would just publish unchanged.

    Scheduled for AFTER this session's transaction commits, not marked
    here: this function runs inside the calling writer's own transaction
    (extraction per entity, registry creation, the ``property_writeback``
    node, entity edits -- hot paths), and marking the shared per
    -(project, property) summary row here would hold its row lock until
    the writer commits, serializing concurrent writers on one project and
    risking deadlock between two writers that touch overlapping property
    sets in different orders. See
    ``facet_summary_dirty_after_commit.schedule_facet_summary_dirty_mark``.
    """

    if not changed_names:
        return
    from backend.core.ontology.branch_visibility import is_main_owned

    if not is_main_owned(row, session):
        return
    from backend.modules.ontology.property_values.facet_summary_dirty_after_commit import (
        schedule_facet_summary_dirty_mark,
    )

    schedule_facet_summary_dirty_mark(session, project_id, set(changed_names))


def _schedule_whole_project_dirty_mark_on_main(
    session: Session, project_id: uuid.UUID, changed: int
) -> None:
    """Whole-project variant for the set-based batch resync paths.

    These (materialization -- already covered separately by property-index
    completion, entity-merge, reclassification, timeseries native-shadow
    sync) do not track which property names a batch touched without a much
    larger change to their set-based/COPY internals, so a batch call marks
    the whole project dirty once instead -- correct within one sweep cycle
    rather than deferring entirely to the 24h staleness backstop. Main
    writes only: these paths run under the ambient branch scope, not a
    per-row object, so the check is ``current_project_branch_id() is None``
    rather than ``is_main_owned``.
    """

    if not changed or current_project_branch_id() is not None:
        return
    from backend.modules.ontology.property_values.facet_summary_dirty_after_commit import (
        schedule_facet_summary_dirty_mark,
    )

    schedule_facet_summary_dirty_mark(session, project_id, None)


def _sync_target_property_values(
    session: Session,
    *,
    target_kind: str,
    target_column: Any,
    target_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    properties: Mapping[str, Any],
    definitions_by_name: Mapping[str, PropertyDefinition] | None,
    existing: dict[str, OntologyPropertyValue] | None = None,
    changed_names: set[str] | None = None,
    protected: Mapping[str, Any] | None = None,
) -> int:
    if definitions_by_name is None:
        definitions_by_name = property_definitions_for_project(
            session, tenant_id=tenant_id, project_id=project_id
        )

    if existing is None:
        existing = {
            row.property_name: row
            for row in session.scalars(
                select(OntologyPropertyValue).where(col(target_column) == target_id)
            )
        }
    if protected is None:
        protected = own_protected_values(session, _ASSET_KINDS[target_kind], [target_id]).get(
            target_id, {}
        )

    desired_names: set[str] = set()
    changed = 0
    # The public JSON never holds a protected value; a reader cleared for one keeps it.
    for raw_name, raw_value in {**protected, **properties}.items():
        name = str(raw_name).strip()
        definition = definitions_by_name.get(name)
        if definition is None or raw_value is None or raw_value == "":
            continue
        desired_names.add(name)
        parsed = parse_property_value(
            raw_value,
            value_type=definition.value_type,
            enum_values=definition.enum_values,
            value_aliases=definition.value_aliases,
        )
        row = existing.get(name)
        if row is None:
            row = OntologyPropertyValue(
                tenant_id=tenant_id,
                project_id=project_id,
                target_kind=target_kind,
                entity_id=target_id if target_kind == PROPERTY_VALUE_TARGET_ENTITY else None,
                relationship_id=(
                    target_id if target_kind == PROPERTY_VALUE_TARGET_RELATIONSHIP else None
                ),
                property_name=name,
                raw_text=parsed.raw_text,
            )
            changed += 1
            if changed_names is not None:
                changed_names.add(name)
        elif (
            row.raw_text == parsed.raw_text
            and row.value_type == parsed.value_type
            and row.parse_status == parsed.parse_status
            # value_text depends on the DEFINITION (enum value_aliases), so a
            # definition change must not be skipped as unchanged. Numeric
            # parsing can also change without changing the retained raw text.
            and row.value_text == parsed.value_text
            and numeric_storage_value(row.value_number)
            == numeric_storage_value(parsed.value_number)
            # A row written before the sidecar kept the time of day has the
            # right day and no instant; it must not read as unchanged.
            and row.value_timestamp == parsed.value_timestamp
        ):
            continue
        else:
            changed += 1
            if changed_names is not None:
                changed_names.add(name)
        row.value_type = parsed.value_type
        row.raw_text = parsed.raw_text
        row.value_text = parsed.value_text
        # The SQL column is NUMERIC and accepts exact int/Decimal values;
        # its legacy model annotation describes the API's numeric output.
        row.value_number = cast(Any, parsed.value_number)
        row.value_boolean = parsed.value_boolean
        row.value_date = parsed.value_date
        row.value_timestamp = parsed.value_timestamp
        row.parse_status = parsed.parse_status
        session.add(row)

    for name, row in existing.items():
        if name not in desired_names:
            session.delete(row)
            changed += 1
            if changed_names is not None:
                changed_names.add(name)
    return changed


_BULK_CHUNK = 500


def sync_property_values_for_entity_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID],
    chunk_callback: Callable[[int, int], None] | None = None,
    mark_dirty: bool = True,
) -> int:
    """Batch re-sync through bounded existing-entity write chunks.

    ``mark_dirty=False`` for a caller that already dirty-marks more
    precisely on its own (materialization: the property-index completion
    hook marks just the mapping's own properties, not the whole project --
    see ``tabular_property_index.py``).
    """

    from backend.modules.ontology.property_values.entity_bulk import (
        sync_existing_entity_property_values,
    )

    changed = sync_existing_entity_property_values(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_ids=entity_ids,
        chunk_callback=chunk_callback,
    )
    if mark_dirty:
        _schedule_whole_project_dirty_mark_on_main(session, project_id, changed)
    return changed


def sync_property_values_for_new_entity_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID],
    chunk_callback: Callable[[int, int], None] | None = None,
    mark_dirty: bool = True,
) -> int:
    """Use the set-based text path when new entities need no canonical parsing.

    ``mark_dirty=False`` for a caller that already dirty-marks more
    precisely on its own (materialization: the property-index completion
    hook marks just the mapping's own properties, not the whole project --
    see ``tabular_property_index.py``).
    """

    ids = entity_ids if isinstance(entity_ids, list) else list(entity_ids)
    changed = parallel_insert_values_for_new_entities(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_ids=ids,
        project_branch_id=current_project_branch_id(),
    )
    if new_entities_require_canonical_property_parser(
        session, tenant_id=tenant_id, project_id=project_id, entity_ids=ids
    ):
        changed += _insert_parsed_values_for_new_entities(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_ids=ids,
            chunk_callback=chunk_callback,
        )
    bindings = geo_bindings_for_project(session, project_id=project_id, tenant_id=tenant_id)
    time_bindings = time_bindings_for_project(session, project_id=project_id, tenant_id=tenant_id)
    if bindings or time_bindings:
        entities = list(session.scalars(select(Entity).where(col(Entity.id).in_(ids))))
        if bindings:
            sync_geo_positions_for_entities(session, entities, bindings_by_type=bindings)
        if time_bindings and sync_entity_valid_windows(entities, bindings_by_type=time_bindings):
            session.add_all(entities)
    if mark_dirty:
        _schedule_whole_project_dirty_mark_on_main(session, project_id, changed)
    return changed


def _insert_parsed_values_for_new_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: list[uuid.UUID],
    chunk_callback: Callable[[int, int], None] | None,
) -> int:
    """Parse-and-COPY typed rows the SQL text fast path could not cover.

    These entities were inserted by the current materialization batch and have
    no typed rows to reconcile against, so the full re-sync — hydrating every
    Entity as an ORM object, re-reading the (empty) typed set, comparing and
    upserting through a staging table — was pure overhead: it dominated the
    ``typed_property_values`` stage at hundreds of microseconds per entity.
    This path reads bare ``(id, tenant, branch, properties)`` tuples, parses
    with THE canonical Python parser (no SQL semantic fork), and COPYs plain
    inserts. It covers exactly the complement of
    ``insert_simple_text_values_for_new_entities`` — every populated value
    whose definition is not an unaliased string/url with a JSON-string value.
    """

    from backend.core.io.postgres_copy import copy_insert_text_rows
    from backend.modules.ontology.property_values.bulk_writes import _VALUE_COLUMNS
    from backend.modules.ontology.property_values.write_metrics import property_write_operation

    definitions = property_definitions_for_project(
        session, tenant_id=tenant_id, project_id=project_id
    )
    if not definitions:
        return 0
    branch_id = current_project_branch_id()
    now = utcnow()
    inserted = 0
    if chunk_callback is not None:
        chunk_callback(0, len(entity_ids))
    for offset in range(0, len(entity_ids), _BULK_CHUNK * 10):
        chunk = entity_ids[offset : offset + _BULK_CHUNK * 10]
        rows: list[tuple[Any, ...]] = []
        for entity_id, entity_tenant_id, entity_project_id, properties in session.execute(
            select(
                col(Entity.id),
                col(Entity.tenant_id),
                col(Entity.project_id),
                col(Entity.properties),
            ).where(col(Entity.id).in_(chunk))
        ):
            for raw_name, raw_value in (properties or {}).items():
                if raw_value is None or raw_value == "":
                    continue
                name = str(raw_name).strip()
                definition = definitions.get(name)
                if definition is None:
                    continue
                # The SQL fast paths already inserted these shapes.
                if (
                    definition.value_type in ("string", "url")
                    and not definition.value_aliases
                    and isinstance(raw_value, str)
                ):
                    continue
                if (
                    definition.value_type == "number"
                    and isinstance(raw_value, str)
                    and len(raw_value.strip(" ")) <= _STRICT_NUMBER_MAX_LENGTH
                    and _STRICT_NUMBER_PY_RE.fullmatch(raw_value.strip(" ")) is not None
                ):
                    continue
                parsed = parse_property_value(
                    raw_value,
                    value_type=definition.value_type,
                    enum_values=definition.enum_values,
                    value_aliases=definition.value_aliases,
                )
                rows.append(
                    (
                        uuid.uuid4(),
                        now,
                        now,
                        entity_tenant_id,
                        entity_project_id,
                        branch_id,
                        PROPERTY_VALUE_TARGET_ENTITY,
                        entity_id,
                        None,
                        name,
                        parsed.value_type,
                        parsed.raw_text,
                        parsed.value_text,
                        parsed.value_number,
                        parsed.value_boolean,
                        parsed.value_date,
                        parsed.value_timestamp,
                        parsed.parse_status,
                    )
                )
        if rows:
            with property_write_operation("insert_parsed") as operation:
                operation.rows = copy_insert_text_rows(
                    session,
                    table_name=OntologyPropertyValue.__tablename__,
                    column_names=list(_VALUE_COLUMNS),
                    rows=rows,
                )
            inserted += len(rows)
        if chunk_callback is not None:
            chunk_callback(min(offset + len(chunk), len(entity_ids)), len(entity_ids))
    return inserted


def sync_property_values_for_relationship_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    relationship_ids: Iterable[uuid.UUID],
) -> int:
    """Batch re-sync of relationship typed rows (property-key rebind, backfill).

    Mirror of :func:`sync_property_values_for_entity_ids` for edges: one
    definitions load, then chunked bulk loads of relationships and their
    existing typed rows (keyed by ``relationship_id``)."""

    ids = [relationship_id for relationship_id in relationship_ids]
    if not ids:
        return 0
    definitions = property_definitions_for_project(
        session, tenant_id=tenant_id, project_id=project_id
    )
    changed = 0
    for offset in range(0, len(ids), _BULK_CHUNK):
        chunk = ids[offset : offset + _BULK_CHUNK]
        existing_by_relationship: dict[uuid.UUID, dict[str, OntologyPropertyValue]] = {}
        for row in session.scalars(
            select(OntologyPropertyValue).where(
                col(OntologyPropertyValue.relationship_id).in_(chunk)
            )
        ):
            if row.relationship_id is None:
                continue
            existing_by_relationship.setdefault(row.relationship_id, {})[row.property_name] = row
        protected = own_protected_values(session, AssetKind.RELATIONSHIP, chunk)
        for relationship in session.scalars(
            select(EntityRelationship).where(col(EntityRelationship.id).in_(chunk))
        ):
            changed += _sync_target_property_values(
                session,
                target_kind=PROPERTY_VALUE_TARGET_RELATIONSHIP,
                target_column=OntologyPropertyValue.relationship_id,
                target_id=relationship.id,
                tenant_id=relationship.tenant_id,
                project_id=relationship.project_id,
                properties=relationship.properties or {},
                definitions_by_name=definitions,
                existing=existing_by_relationship.get(relationship.id, {}),
                protected=protected.get(relationship.id, {}),
            )
    _schedule_whole_project_dirty_mark_on_main(session, project_id, changed)
    return changed


def ensure_property_definitions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entries: Iterable[Mapping[str, Any]],
    created_by: uuid.UUID | None = None,
) -> int:
    """Create canonical definitions for inline type-property entries that lack
    one (first-use auto-create; never mutates an existing definition)."""

    definitions = property_definitions_for_project(
        session, tenant_id=tenant_id, project_id=project_id
    )
    created = 0
    for entry in entries:
        name = str(entry.get("name") or "").strip()
        if not name or name in definitions:
            continue
        definition = OntologyPropertyDefinition(
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
            display_name=(str(entry.get("display_name") or "")[:128]) or None,
            value_type=str(entry.get("type") or "string"),
            enum_values=list(entry.get("enum_values") or []),
            description=str(entry.get("description") or "") or None,
            created_by=created_by,
        )
        # Concurrent type creations can race on the unique name; the loser
        # adopts the winner's row instead of failing the request.
        try:
            with session.begin_nested():
                session.add(definition)
                session.flush()
        except IntegrityError:
            winner = session.scalars(
                select(OntologyPropertyDefinition)
                .where(col(OntologyPropertyDefinition.project_id) == project_id)
                .where(col(OntologyPropertyDefinition.name) == name)
            ).first()
            if winner is None:
                continue
            definitions[name] = PropertyDefinition.from_row(winner)
        else:
            created += 1
            definitions[name] = PropertyDefinition.from_row(definition)
    return created


__all__ = [
    "ensure_property_definitions",
    "property_definitions_for_project",
    "sync_entity_property_values",
    "sync_relationship_property_values",
]
