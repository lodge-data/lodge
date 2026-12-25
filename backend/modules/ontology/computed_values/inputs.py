"""Record the inputs a computed property value was derived from.

A producing run (a governed operation run, or a pipeline run's
``property_writeback`` step) writes per-value provenance naming itself. Here it
also records what it read: per input entity, a fingerprint of each input
property's value and the entity's valid-time window. Inputs are read before
the run's own writes land, and any property the run itself wrote is dropped
from its inputs afterwards, so a run that reads a value and then rewrites it
never reports itself stale.

Fingerprints are taken from the stored property document, the same source the
staleness check compares against, so a value that did not change can never
read as changed because two readers rendered it differently.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import load_only
from sqlmodel import Session, col, select

from backend.core.ontology.provenance.properties import value_fingerprint
from backend.models.base import utcnow
from backend.models.knowledge.computed_value_inputs import ComputedValueInput
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_ledger.store import logical_entity_ids

#: ``wanted`` value meaning "every property the entity holds".
ALL_PROPERTIES = None

_TARGET_PROPERTY_ENTITY_REF = "target_property_entity:"


@dataclass(frozen=True)
class InputRead:
    """One input entity as a run read it, keyed by its logical (Main) id."""

    entity_id: uuid.UUID
    property_fingerprints: dict[str, str | None] = field(default_factory=dict)
    valid_from: datetime | None = None
    valid_to: datetime | None = None


def fingerprint_property(properties: Mapping[str, Any], name: str) -> str | None:
    """The fingerprint of ``properties[name]``, or ``None`` when it is absent."""

    return value_fingerprint(properties[name]) if name in properties else None


def read_inputs(
    session: Session, wanted: Mapping[uuid.UUID, Collection[str] | None]
) -> list[InputRead]:
    """Fingerprint the named properties of each entity, as they stand now.

    ``wanted`` maps a physical entity id (Main row or branch working copy) to
    the property names read from it, or ``ALL_PROPERTIES``. Results are keyed by
    logical id, so a working copy and its Main row collapse into one input.
    """

    if not wanted:
        return []
    entities = session.exec(
        select(Entity)
        .where(col(Entity.id).in_(list(wanted)))
        .execution_options(include_all_project_branches=True)
    ).all()
    logical = logical_entity_ids(session, entities)
    reads: dict[uuid.UUID, InputRead] = {}
    for entity in entities:
        properties = dict(entity.properties or {})
        names = wanted[entity.id]
        if names is ALL_PROPERTIES:
            names = [name for name in properties if not name.startswith("_")]
        logical_id = logical.get(entity.id, entity.id)
        prior = reads.get(logical_id)
        fingerprints = dict(prior.property_fingerprints) if prior else {}
        fingerprints.update({name: fingerprint_property(properties, name) for name in names})
        reads[logical_id] = InputRead(
            entity_id=logical_id,
            property_fingerprints=fingerprints,
            valid_from=entity.valid_from,
            valid_to=entity.valid_to,
        )
    return list(reads.values())


def merge_wanted(
    wanted: dict[uuid.UUID, set[str] | None], entity_id: uuid.UUID, names: Iterable[str] | None
) -> None:
    """Add ``names`` read from ``entity_id``; ``ALL_PROPERTIES`` absorbs any list."""

    current = wanted.get(entity_id, set())
    if names is ALL_PROPERTIES or current is ALL_PROPERTIES:
        wanted[entity_id] = ALL_PROPERTIES
        return
    wanted[entity_id] = current | {str(name) for name in names}


# ---------------------------------------------------------------- operations


def capture_operation_inputs(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> list[InputRead]:
    """What an operation run read, fingerprinted before its effects apply.

    A function-backed run reads the whole target and, when configured, the
    graph snapshot stored for the run. Every other run reads exactly the target
    properties its effect bindings name. Run parameters are fixed facts of the
    run, not graph inputs, and never make it stale.
    """

    wanted: dict[uuid.UUID, set[str] | None] = {}
    if operation_type.execution_adapter == "function":
        merge_wanted(wanted, target.id, ALL_PROPERTIES)
        for entity_id, names in _snapshot_reads(session, run):
            merge_wanted(wanted, entity_id, names)
    referenced = _target_property_bindings(operation_type.effect_schema)
    if referenced:
        merge_wanted(wanted, target.id, referenced)
    return read_inputs(session, wanted)


@contextmanager
def recording_operation_inputs(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> Iterator[None]:
    """Capture a run's inputs before the wrapped effects write, store them after.

    Nothing is stored when the effects raise: the run's savepoint discards its
    writes, and with them anything that could have gone stale.
    """

    inputs = capture_operation_inputs(
        session, operation_type=operation_type, run=run, target=target
    )
    yield
    store_operation_inputs(session, run=run, inputs=inputs)


def store_operation_inputs(
    session: Session, *, run: OntologyOperationRun, inputs: list[InputRead]
) -> None:
    """Persist ``inputs`` for ``run``, minus everything the run itself wrote.

    A run that wrote no property value has nothing to go stale, so it records
    nothing.
    """

    # Equality on the tenant (not IS NOT DISTINCT FROM) so the lookup is an
    # index condition on (tenant_id, source_kind, source_id).
    tenant_clause = (
        col(OntologyPropertyProvenance.tenant_id).is_(None)
        if run.tenant_id is None
        else col(OntologyPropertyProvenance.tenant_id) == run.tenant_id
    )
    rows = session.exec(
        select(OntologyPropertyProvenance.entity_id, OntologyPropertyProvenance.property_name)
        .where(tenant_clause)
        .where(OntologyPropertyProvenance.source_kind == AssetKind.ONTOLOGY_OPERATION.value)
        .where(OntologyPropertyProvenance.source_id == run.id)
        .execution_options(include_all_project_branches=True)
    ).all()
    produced = logical_pairs(
        session, ((entity_id, name) for entity_id, name in rows if entity_id is not None)
    )
    if produced:
        _store(
            session,
            tenant_id=run.tenant_id,
            producer={"operation_run_id": run.id, "pipeline_run_id": None, "node_key": None},
            inputs=inputs,
            produced=produced,
        )


def store_pipeline_inputs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    pipeline_run_id: uuid.UUID,
    node_key: str,
    inputs: list[InputRead],
    produced: set[tuple[uuid.UUID, str]],
) -> None:
    """Persist a pipeline step's inputs; ``produced`` holds logical (entity, property) pairs."""

    if produced:
        _store(
            session,
            tenant_id=tenant_id,
            producer={
                "operation_run_id": None,
                "pipeline_run_id": pipeline_run_id,
                "node_key": node_key,
            },
            inputs=inputs,
            produced=produced,
        )


def logical_pairs(
    session: Session, pairs: Iterable[tuple[uuid.UUID, str]]
) -> set[tuple[uuid.UUID, str]]:
    """Map (physical entity id, property) pairs to logical entity ids."""

    pairs = list(pairs)
    if not pairs:
        return set()
    entities = session.exec(
        select(Entity)
        .options(load_only(Entity.id, Entity.project_branch_id))  # type: ignore[arg-type]
        .where(col(Entity.id).in_({entity_id for entity_id, _ in pairs}))
        .execution_options(include_all_project_branches=True)
    ).all()
    logical = logical_entity_ids(session, entities)
    return {(logical.get(entity_id, entity_id), name) for entity_id, name in pairs}


#: Rows per insert: well under Postgres' 65,535 bind parameters (9 per row).
_INSERT_BATCH = 1000


def _store(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    producer: dict[str, Any],
    inputs: list[InputRead],
    produced: set[tuple[uuid.UUID, str]],
) -> None:
    values = []
    for read in inputs:
        fingerprints = {
            name: fingerprint
            for name, fingerprint in read.property_fingerprints.items()
            if (read.entity_id, name) not in produced
        }
        if not fingerprints and read.property_fingerprints:
            # Every property read from this entity was rewritten by the run.
            continue
        values.append(
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                **producer,
                "entity_id": read.entity_id,
                "property_fingerprints": fingerprints,
                "valid_from": read.valid_from,
                "valid_to": read.valid_to,
                "created_at": utcnow(),
            }
        )
    if producer["operation_run_id"] is not None:
        index_elements, where = ["operation_run_id", "entity_id"], "operation_run_id IS NOT NULL"
    else:
        index_elements = ["pipeline_run_id", "node_key", "entity_id"]
        where = "pipeline_run_id IS NOT NULL"
    for start in range(0, len(values), _INSERT_BATCH):
        statement = pg_insert(ComputedValueInput).values(values[start : start + _INSERT_BATCH])
        session.execute(
            statement.on_conflict_do_update(
                index_elements=index_elements,
                index_where=text(where),
                set_={
                    "property_fingerprints": statement.excluded.property_fingerprints,
                    "valid_from": statement.excluded.valid_from,
                    "valid_to": statement.excluded.valid_to,
                    "created_at": statement.excluded.created_at,
                },
            )
        )


def _snapshot_reads(
    session: Session, run: OntologyOperationRun
) -> list[tuple[uuid.UUID, list[str]]]:
    """(entity id, property names) for every entity in the run's stored graph snapshot."""

    raw = session.exec(
        select(OntologyOperationInputSnapshot.snapshot).where(
            OntologyOperationInputSnapshot.operation_run_id == run.id
        )
    ).first()
    if raw is None:
        return []
    snapshot = json.loads(raw) if isinstance(raw, str) else raw
    reads: list[tuple[uuid.UUID, list[str]]] = []
    for row in snapshot.get("entities") or ():
        if not isinstance(row, dict):
            continue
        try:
            entity_id = uuid.UUID(str(row.get("id")))
        except ValueError:
            continue
        properties = row.get("properties")
        reads.append((entity_id, list(properties) if isinstance(properties, dict) else []))
    return reads


def _target_property_bindings(schema: Any) -> set[str]:
    """Every target property an effect schema reads through a binding."""

    found: set[str] = set()
    stack = [schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            name = node.get("target_property")
            if isinstance(name, str) and name:
                found.add(name)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str) and node.startswith(_TARGET_PROPERTY_ENTITY_REF):
            name = node[len(_TARGET_PROPERTY_ENTITY_REF) :]
            if name:
                found.add(name)
    return found


__all__ = [
    "InputRead",
    "fingerprint_property",
    "logical_pairs",
    "merge_wanted",
    "read_inputs",
    "recording_operation_inputs",
    "store_pipeline_inputs",
]
