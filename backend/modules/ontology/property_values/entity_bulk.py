"""Chunked existing-entity typed-property reconciliation."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import islice
from typing import Any

from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    current_project_branch_id,
)
from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by, owner_of_label
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import (
    PROPERTY_VALUE_TARGET_ENTITY,
    OntologyPropertyValue,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_types.time_binding import (
    sync_entity_valid_windows,
    time_bindings_for_project,
)
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities
from backend.modules.ontology.property_values.bulk_writes import (
    delete_property_value_ids,
    insert_missing_property_values,
    upsert_property_values,
)
from backend.modules.ontology.property_values.parsing import (
    numeric_storage_value,
    parse_property_value,
)
from backend.modules.ontology.property_values.write_metrics import property_write_operation
from backend.modules.permissions.data_access.property_values import own_protected_values

_ENTITY_CHUNK = 500


class IndexRepairPageLimitExceeded(ValueError):
    """A single repair page exceeded a limit before any index writes."""

    def __init__(self, message: str, *, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class PropertyIndexRepairLimits:
    """One cancellable page of typed-index repair, without entity/geo writes."""

    entities: int = 128
    values: int = 20_000
    changes: int = 2_000


def sync_existing_entity_property_values(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID],
    chunk_callback: Callable[[int, int], None] | None = None,
    property_names: Iterable[str] | None = None,
    repair_limits: PropertyIndexRepairLimits | None = None,
) -> int:
    """Reconcile typed values, optionally limited to selected properties.

    Repair limits select a single bounded, cancellable page that changes only
    typed index rows. Entity validity and geographic projections are preserved.
    The caller owns the transaction and any whole-run budget or coverage proof.
    """

    from backend.modules.ontology.property_values.service import (
        property_definitions_for_project,
    )

    # Finalization already supplies a bounded list per page. Reusing it avoids
    # a second allocation for every page; other callers' iterables are still
    # consumed exactly once here.
    if repair_limits is not None:
        if (
            chunk_callback is None
            or not 0 < repair_limits.entities <= _ENTITY_CHUNK
            or repair_limits.values < 0
            or repair_limits.changes < 0
        ):
            raise ValueError("Index repair requires cancellation and bounded page limits")
        ids = list(islice(entity_ids, repair_limits.entities + 1))
        if len(ids) > repair_limits.entities or len(set(ids)) != len(ids):
            raise ValueError("Index repair entity selection exceeds its bound or repeats an ID")
    else:
        ids = entity_ids if isinstance(entity_ids, list) else list(entity_ids)
    names = frozenset(property_names) if property_names is not None else None
    if not ids or names == frozenset():
        return 0
    definitions = property_definitions_for_project(
        session, tenant_id=tenant_id, project_id=project_id
    )
    bindings = (
        geo_bindings_for_project(session, project_id=project_id, tenant_id=tenant_id)
        if repair_limits is None
        else {}
    )
    time_bindings = (
        time_bindings_for_project(session, project_id=project_id, tenant_id=tenant_id)
        if repair_limits is None
        else {}
    )
    branch_id = current_project_branch_id()
    now = utcnow()
    changed = 0
    if chunk_callback is not None:
        chunk_callback(0, len(ids))
    for offset in range(0, len(ids), _ENTITY_CHUNK):
        chunk = ids[offset : offset + _ENTITY_CHUNK]
        existing_by_entity: dict[uuid.UUID, dict[str, Any]] = {}
        with property_write_operation("read_existing"):
            existing_values = sa_select(
                col(OntologyPropertyValue.id),
                col(OntologyPropertyValue.entity_id),
                col(OntologyPropertyValue.property_name),
                col(OntologyPropertyValue.raw_text),
                col(OntologyPropertyValue.value_type),
                col(OntologyPropertyValue.parse_status),
                col(OntologyPropertyValue.value_text),
                col(OntologyPropertyValue.value_number),
                col(OntologyPropertyValue.value_boolean),
                col(OntologyPropertyValue.value_date),
                col(OntologyPropertyValue.value_timestamp),
                col(OntologyPropertyValue.project_branch_id),
                col(OntologyPropertyValue.project_id),
                col(OntologyPropertyValue.tenant_id),
                col(OntologyPropertyValue.target_kind),
            ).where(col(OntologyPropertyValue.entity_id).in_(chunk))
            if names is not None:
                existing_values = existing_values.where(
                    col(OntologyPropertyValue.property_name).in_(names)
                )
            if repair_limits is not None:
                existing_values = existing_values.limit(repair_limits.values + 1)
            for count, row in enumerate(session.execute(existing_values), 1):
                if repair_limits is not None and count > repair_limits.values:
                    raise IndexRepairPageLimitExceeded(
                        "Index repair values exceed the page bound", kind="values"
                    )
                if repair_limits is not None and (
                    (row.project_id, row.tenant_id, row.target_kind)
                    != (project_id, tenant_id, PROPERTY_VALUE_TARGET_ENTITY)
                    or owner_of_label(
                        row.project_branch_id,
                        table=OntologyPropertyValue.__tablename__,
                        session=session,
                    )
                    != branch_id
                    or row.property_name in existing_by_entity.get(row.entity_id, {})
                ):
                    raise ValueError("Index repair values are outside their ownership scope")
                if row.entity_id is not None:
                    existing_by_entity.setdefault(row.entity_id, {})[row.property_name] = row
        with property_write_operation("read_entities"):
            entity_query = select(Entity).where(col(Entity.id).in_(chunk))
            if repair_limits is not None:
                entity_query = entity_query.with_for_update(read=True).execution_options(
                    populate_existing=True
                )
            chunk_entities = list(session.scalars(entity_query))
            if repair_limits is not None and (
                len(chunk_entities) != len(chunk)
                or any(
                    (entity.project_id, entity.tenant_id) != (project_id, tenant_id)
                    or not is_owned_by(entity, branch_id)
                    for entity in chunk_entities
                )
            ):
                raise ValueError("Index repair entities are missing or outside the owned scope")
        inserts: dict[tuple[uuid.UUID, str], dict[str, Any]] = {}
        upserts: dict[tuple[uuid.UUID, str], dict[str, Any]] = {}
        delete_row_ids: list[uuid.UUID] = []
        desired_value_count = 0
        protected = own_protected_values(session, AssetKind.ENTITY, chunk)
        for entity in chunk_entities:
            existing = existing_by_entity.get(entity.id, {})
            desired_names: set[str] = set()
            for raw_name, raw_value in {
                **protected.get(entity.id, {}),
                **(entity.properties or {}),
            }.items():
                name = str(raw_name).strip()
                if names is not None and name not in names:
                    continue
                definition = definitions.get(name)
                if definition is None or raw_value is None or raw_value == "":
                    continue
                desired_names.add(name)
                desired_value_count += 1
                if repair_limits is not None and desired_value_count > repair_limits.values:
                    raise IndexRepairPageLimitExceeded(
                        "Index repair desired values exceed the page bound", kind="values"
                    )
                parsed = parse_property_value(
                    raw_value,
                    value_type=definition.value_type,
                    enum_values=definition.enum_values,
                    value_aliases=definition.value_aliases,
                )
                prior = existing.get(name)
                if (
                    prior is not None
                    and prior.raw_text == parsed.raw_text
                    and prior.value_type == parsed.value_type
                    and prior.parse_status == parsed.parse_status
                    and prior.value_text == parsed.value_text
                    # COPY serializes floats as decimal text into NUMERIC;
                    # PostgreSQL returns Decimal, not the binary float.
                    and prior.value_number == numeric_storage_value(parsed.value_number)
                    and prior.value_boolean == parsed.value_boolean
                    and prior.value_date == parsed.value_date
                    and prior.value_timestamp == parsed.value_timestamp
                ):
                    continue
                changed += 1
                writes = inserts if prior is None else upserts
                writes[(entity.id, name)] = {
                    "id": uuid.uuid4(),
                    "created_at": now,
                    "updated_at": now,
                    "tenant_id": entity.tenant_id,
                    "project_id": entity.project_id,
                    "project_branch_id": branch_id,
                    "target_kind": PROPERTY_VALUE_TARGET_ENTITY,
                    "entity_id": entity.id,
                    "relationship_id": None,
                    "property_name": name,
                    "value_type": parsed.value_type,
                    "raw_text": parsed.raw_text,
                    "value_text": parsed.value_text,
                    "value_number": parsed.value_number,
                    "value_boolean": parsed.value_boolean,
                    "value_date": parsed.value_date,
                    "value_timestamp": parsed.value_timestamp,
                    "parse_status": parsed.parse_status,
                }
            for name, prior in existing.items():
                if name in desired_names:
                    continue
                if not is_owned_by(prior, branch_id):
                    target = "Main" if is_main_owned(prior) else "another branch"
                    raise BranchScopeViolation(
                        f"cannot delete a {target} typed property row from this branch"
                    )
                delete_row_ids.append(prior.id)
                changed += 1
        if repair_limits is not None and changed > repair_limits.changes:
            raise IndexRepairPageLimitExceeded(
                "Index repair changes exceed the remaining write budget", kind="changes"
            )
        insert_missing_property_values(session, values=list(inserts.values()))
        upsert_property_values(session, values=list(upserts.values()))
        delete_property_value_ids(session, row_ids=delete_row_ids)
        if repair_limits is None:
            sync_geo_positions_for_entities(
                session,
                chunk_entities,
                bindings_by_type=bindings,
            )
        if time_bindings and sync_entity_valid_windows(
            chunk_entities, bindings_by_type=time_bindings
        ):
            session.add_all(chunk_entities)
            session.flush()
        if chunk_callback is not None:
            chunk_callback(min(offset + len(chunk), len(ids)), len(ids))
    return changed


__all__ = ["PropertyIndexRepairLimits", "sync_existing_entity_property_values"]
