"""Set-based rerun updates for prior tabular entities that skip unchanged rows."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import bindparam, event, text
from sqlalchemy.engine import Connection, ExceptionContext
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_mapping_rows
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.core.ontology.registry.property_merging import preserve_time_series_properties
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.foreign_inbound import lift_foreign_link_tombstones
from backend.modules.ontology.identity_resolution.revisions.merged_members import (
    resolution_merged_member_ids,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.source_writeback.holds import held_out
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.property_merge_sql import (
    MERGED_PROPERTIES as _MERGED_PROPERTIES,
)
from backend.modules.ontology.tabular_mapping.materialization.property_merge_sql import (
    PROPERTIES_UNCHANGED_PREDICATE as _PROPERTIES_UNCHANGED_PREDICATE,
)
from backend.modules.ontology.tabular_mapping.materialization.property_merge_sql import (
    without_transaction_marker,
)

_STAGE_TABLE = "tmp_tabular_entity_updates"
_CHANGES_TABLE = "tmp_tabular_entity_changes"
_SCRATCH_STATE_KEY = "tabular_entity_update_scratch_state"
_PROPERTIES_TYPE_KEY = "tabular_entity_properties_type"

_STAGE_COLUMN_DEFINITIONS = (
    ("id", "uuid PRIMARY KEY"),
    ("project_id", "uuid NOT NULL"),
    ("tenant_id", "uuid"),
    ("updated_at", "timestamp with time zone NOT NULL"),
    ("entity_type", "varchar(64) NOT NULL"),
    ("canonical_name", "varchar(512) NOT NULL"),
    ("properties", "jsonb NOT NULL"),
    ("context_summary", "text NOT NULL"),
    ("source_mapping_id", "uuid"),
    ("source_identity_key", "varchar(128)"),
    ("projection_run_id", "uuid"),
    ("source_asset_kind", "varchar(64)"),
    ("source_asset_id", "uuid"),
    ("source_materialization_id", "uuid"),
    ("source_locator", "jsonb"),
    ("output_locator", "jsonb"),
    ("projector_id", "varchar(160)"),
    ("write_scope", "varchar(256)"),
    ("confidence", "double precision"),
    ("review_status", "varchar(32) NOT NULL"),
    ("project_branch_id", "uuid"),
)
_STAGE_COLUMNS = tuple(name for name, _definition in _STAGE_COLUMN_DEFINITIONS)
_STAGE_JSON_COLUMNS = ("properties", "source_locator", "output_locator")

_CREATE_STAGE_TABLE_SQL = text(
    f"""
    CREATE TEMPORARY TABLE IF NOT EXISTS {_STAGE_TABLE} (
        {", ".join(f"{name} {definition}" for name, definition in _STAGE_COLUMN_DEFINITIONS)}
    ) ON COMMIT PRESERVE ROWS
    """
)
_CREATE_CHANGES_TABLE_SQL = text(
    f"""
    CREATE TEMPORARY TABLE IF NOT EXISTS {_CHANGES_TABLE} (
        id uuid PRIMARY KEY,
        name_changed boolean NOT NULL,
        properties_changed boolean NOT NULL,
        audit_changed boolean NOT NULL,
        merged_properties jsonb
    ) ON COMMIT PRESERVE ROWS
    """
)
_TRUNCATE_SCRATCH_SQL = text(f"TRUNCATE {_STAGE_TABLE}, {_CHANGES_TABLE}")

#: Scalar projection columns the source row determines. ``projection_run_id``,
#: ``source_materialization_id`` and ``source_locator`` are deliberately
#: absent: they name the run that last wrote the entity, so comparing them
#: would mark every prior entity changed on every rerun. An unchanged entity
#: keeps the stamp of the run that last changed it; the run's contribution
#: row is what records that this run saw the source row.
_STABLE_SCALAR_COLUMNS = (
    "source_mapping_id",
    "source_identity_key",
    "source_asset_kind",
    "source_asset_id",
    "projector_id",
    "write_scope",
    "confidence",
    "review_status",
    "project_branch_id",
)

#: ``_tabular.source_transaction_id`` names the ingest transaction the row
#: was read from, not the row's content: a re-ingest of identical rows must
#: still count as unchanged. Compared with the key removed on both sides; a
#: changed entity is written with the fresh value like every other key.

_ENTITY_PROPERTIES_TYPE_SQL = text(
    "SELECT data_type FROM information_schema.columns "
    "WHERE table_schema = current_schema() AND table_name = 'entities' "
    "AND column_name = 'properties'"
)


def _entity_properties_column_type(session: Session) -> str:
    """The deployed type of ``entities.properties``: ``json`` or ``jsonb``.

    The model declares JSONB, but a database migrated before the column was
    converted still holds ``json``, which has no ``||`` and cannot coalesce
    against a jsonb literal. The merge is done in jsonb and cast back to the
    deployed type so both shapes work.
    """

    connection = session.connection()
    cached = connection.info.get(_PROPERTIES_TYPE_KEY)
    if cached in ("json", "jsonb"):
        return str(cached)
    data_type = session.execute(_ENTITY_PROPERTIES_TYPE_SQL).scalar()
    if data_type not in ("json", "jsonb"):
        raise RuntimeError(f"unexpected entities.properties column type: {data_type!r}")
    connection.info[_PROPERTIES_TYPE_KEY] = data_type
    return str(data_type)


def _mark_scratch_ready(connection: Connection) -> None:
    if connection.info.get(_SCRATCH_STATE_KEY) == "pending":
        connection.info[_SCRATCH_STATE_KEY] = "ready"


def _forget_rolled_back_scratch(connection: Connection) -> None:
    # An invalidated physical connection has no reusable scratch tables.
    # Do not reconnect during rollback and mask the original driver error.
    if connection.invalidated or connection.closed:
        return
    if connection.info.get(_SCRATCH_STATE_KEY) in {"pending", "uncertain"}:
        connection.info.pop(_SCRATCH_STATE_KEY, None)


def _mark_scratch_savepoint_uncertain(connection: Connection, _name: str, _context: Any) -> None:
    if connection.invalidated or connection.closed:
        return
    if connection.info.get(_SCRATCH_STATE_KEY) == "pending":
        connection.info[_SCRATCH_STATE_KEY] = "uncertain"


def _forget_failed_scratch_transaction(context: ExceptionContext) -> None:
    connection = context.connection
    if connection is None or connection.invalidated or connection.closed:
        return
    # A commit callback cannot certify success: DBAPI commit can still fail.
    connection.info.pop(_SCRATCH_STATE_KEY, None)


def _ensure_scratch_hooks(connection: Connection) -> None:
    """Attach transactional state hooks to this Connection wrapper once."""

    if not event.contains(connection.engine, "handle_error", _forget_failed_scratch_transaction):
        event.listen(connection.engine, "handle_error", _forget_failed_scratch_transaction)
    for event_name, callback in (
        ("commit", _mark_scratch_ready),
        ("rollback", _forget_rolled_back_scratch),
        ("rollback_savepoint", _mark_scratch_savepoint_uncertain),
    ):
        if not event.contains(connection, event_name, callback):
            event.listen(connection, event_name, callback)


def _ensure_scratch_tables(session: Session) -> None:
    """Create narrow staging tables once per physical PostgreSQL connection.

    The tables survive phase commits. Each invocation explicitly clears them
    before and after use, so unrelated transactions on the pooled connection
    do not pay PostgreSQL's ``ON COMMIT DELETE ROWS`` work. A creation done in
    a transaction that later rolls back is not cached as ready.
    """

    connection = session.connection()
    # ``Connection.info`` belongs to the pooled DBAPI connection, while event
    # listeners belong to this transient SQLAlchemy Connection wrapper. A
    # marker in ``info`` would therefore outlive the listeners and let a later
    # wrapper cache a rolled-back creation as ready.
    _ensure_scratch_hooks(connection)
    if connection.info.get(_SCRATCH_STATE_KEY) in ("pending", "ready"):
        return
    # A savepoint rollback can preserve or remove a pending creation;
    # IF NOT EXISTS handles both without touching rows in a surviving table.
    session.execute(_CREATE_STAGE_TABLE_SQL)
    session.execute(_CREATE_CHANGES_TABLE_SQL)
    connection.info[_SCRATCH_STATE_KEY] = "pending"


def persist_existing_tabular_entity_updates(
    session: Session,
    *,
    values: list[dict[str, Any]],
) -> set[uuid.UUID]:
    """Apply compiled rerun values with scoped set-based updates.

    Returns the ids of entities whose stored row actually changed. A staged
    row whose name, alias contribution, entity type, merged properties, and
    stable projection columns all equal the stored row is not written at all:
    no ``updated_at`` bump, no trigger, no branch change, and the caller
    leaves its typed property index alone.

    Compare generated values even when the source transaction is unchanged;
    mapping repairs and incomplete prior output still require reconciliation.

    Every prior entity is revived except one an active revision merged away;
    that archive belongs to the resolution read model and stays in place. A
    revive counts as a change.
    """

    if not values:
        return set()
    merged = resolution_merged_member_ids(
        session,
        project_ids={value["project_id"] for value in values},
        entity_ids=[value["id"] for value in values],
    )
    if session.get_bind().dialect.name != "postgresql":
        changed = _persist_with_orm(session, values=values, merged=merged)
    else:
        changed = _persist_with_sql(session, values=values, merged=merged)
        if changed and values[0]["project_branch_id"] is not None:
            _record_updated_branch_changes(session, values=values, changed=changed)
    # A revive is a change: lift the archive tombstones of the revived rows.
    lift_foreign_link_tombstones(session, changed - merged)
    return changed


def _persist_with_orm(
    session: Session, *, values: list[dict[str, Any]], merged: set[uuid.UUID]
) -> set[uuid.UUID]:
    changed: set[uuid.UUID] = set()
    for value in values:
        entity = session.get(Entity, value["id"])
        if entity is None:
            continue
        entity = ensure_branch_entity(session, entity)
        before = (
            entity.canonical_name,
            list(entity.aliases),
            dict(entity.properties or {}),
            entity.archived_at,
        )
        entity.canonical_name = value["canonical_name"]
        if entity.canonical_name not in entity.aliases:
            entity.aliases = [*entity.aliases, entity.canonical_name]
        previous_properties = entity.properties or {}
        candidate_properties = preserve_time_series_properties(
            {**previous_properties, **held_out(previous_properties, value["properties"])},
            (previous_properties,),
        )
        if without_transaction_marker(candidate_properties) != without_transaction_marker(
            previous_properties
        ):
            entity.properties = candidate_properties
        if entity.id not in merged:
            entity.archived_at = None
        after = (entity.canonical_name, entity.aliases, entity.properties, entity.archived_at)
        if before != after:
            changed.add(entity.id)
    return changed


def _persist_with_sql(
    session: Session, *, values: list[dict[str, Any]], merged: set[uuid.UUID]
) -> set[uuid.UUID]:
    # An empty expanding IN renders as an integer-typed NULL subselect, which
    # Postgres refuses to compare with a uuid column; with nothing merged the
    # revive is unconditional.
    revive_clause = (
        "CASE WHEN staged.id IN :merged_ids THEN entity.archived_at ELSE NULL END"
        if merged
        else "NULL"
    )
    properties_type = _entity_properties_column_type(session)
    _ensure_scratch_tables(session)
    session.execute(_TRUNCATE_SCRATCH_SQL)
    copy_insert_mapping_rows(
        session,
        table_name=_STAGE_TABLE,
        column_names=_STAGE_COLUMNS,
        rows=({column: value[column] for column in _STAGE_COLUMNS} for value in values),
        json_columns=_STAGE_JSON_COLUMNS,
    )
    # Temporary tables are not analyzed by autovacuum. Give the planner the
    # actual window size before joining the much larger entity table.
    session.execute(text(f"ANALYZE {_STAGE_TABLE}"))
    params: dict[str, Any] = {"merged_ids": list(merged)} if merged else {}
    binds: list[Any] = [bindparam("merged_ids", expanding=True)] if merged else []
    session.execute(text(_diff_statement(revive_clause)).bindparams(*binds), params)
    changed_rows = session.execute(
        text(
            f"SELECT id FROM {_CHANGES_TABLE} "
            "WHERE name_changed OR properties_changed OR audit_changed"
        )
    )
    changed = {uuid.UUID(str(row[0])) for row in changed_rows}
    if changed:
        session.execute(text(f"ANALYZE {_CHANGES_TABLE}"))
        statement = _update_statement(revive_clause, properties_type)
        written = [value for value in values if value["id"] in changed]
        with materialization_input_rows(session, "entity", written):
            session.execute(text(statement).bindparams(*binds), params)
    session.execute(_TRUNCATE_SCRATCH_SQL)
    return changed


_MATCH = (
    "entity.id = staged.id "
    "AND entity.project_id = staged.project_id "
    "AND entity.tenant_id IS NOT DISTINCT FROM staged.tenant_id "
    "AND "
    + same_scope_sql(
        "entity.project_branch_id",
        "staged.project_branch_id",
        left_table="entities",
        right_table=_STAGE_TABLE,
    )
)


def _diff_statement(revive_clause: str) -> str:
    """Compare every staged row with its stored row exactly once.

    Compare the exact merged object with the stored object, ignoring the
    transaction marker. Ordinary nested objects retain replacement semantics;
    temporal-shadow names survive replacement. Only that name array needs a
    union, and only when the incoming array does not already contain it.
    No executor rows are generated for the entity's other properties.
    """

    audit_predicate = " OR ".join(
        [
            "coalesce(entity.context_summary, staged.context_summary) "
            "IS DISTINCT FROM entity.context_summary",
            "CAST(entity.output_locator AS jsonb) "
            "IS DISTINCT FROM CAST(staged.output_locator AS jsonb)",
            *(
                f"entity.{column} IS DISTINCT FROM staged.{column}"
                for column in _STABLE_SCALAR_COLUMNS
            ),
        ]
    )
    properties_changed = (
        "entity.entity_type IS DISTINCT FROM staged.entity_type "
        "OR NOT ("
        f"{_PROPERTIES_UNCHANGED_PREDICATE}"
        ")"
    )
    return f"""
        INSERT INTO {_CHANGES_TABLE}
            (id, name_changed, properties_changed, audit_changed, merged_properties)
        SELECT staged.id,
               (
                 entity.canonical_name IS DISTINCT FROM staged.canonical_name
                 OR NOT (staged.canonical_name = ANY(coalesce(entity.aliases, '{{}}')))
                 OR entity.archived_at IS DISTINCT FROM ({revive_clause})
               ) AS name_changed,
               delta.properties_changed,
               ({audit_predicate}) AS audit_changed,
               CASE WHEN delta.properties_changed THEN {_MERGED_PROPERTIES} END
                   AS merged_properties
        FROM {_STAGE_TABLE} AS staged
        JOIN entities AS entity ON {_MATCH}
        CROSS JOIN LATERAL (
            SELECT ({properties_changed}) AS properties_changed
            OFFSET 0
        ) AS delta
        """


def _update_statement(revive_clause: str, properties_type: str) -> str:
    """Write each changed row once without firing unrelated triggers.

    Postgres fires a column-scoped row trigger for every row whose SET list
    names the column, changed or not. ``entities`` carries a per-row
    search-terms trigger on canonical_name / aliases / archived_at and a
    subject-assignment trigger on entity_type / properties. Seven mutually
    exclusive change masks keep each row to one physical UPDATE while naming
    only the columns that actually changed. Run provenance is stamped for every
    changed row; stable audit fields are omitted when they compare equal.
    """

    aliases_clause = (
        "CASE WHEN staged.canonical_name = ANY(entity.aliases) THEN entity.aliases "
        "ELSE array_append(entity.aliases, staged.canonical_name) END"
    )
    run_assignments = """updated_at = staged.updated_at,
            projection_run_id = staged.projection_run_id,
            source_materialization_id = staged.source_materialization_id,
            source_locator = staged.source_locator"""
    audit_assignments = """context_summary = coalesce(
                entity.context_summary, staged.context_summary
            ),
            source_mapping_id = staged.source_mapping_id,
            source_identity_key = staged.source_identity_key,
            source_asset_kind = staged.source_asset_kind,
            source_asset_id = staged.source_asset_id,
            output_locator = staged.output_locator,
            projector_id = staged.projector_id,
            write_scope = staged.write_scope,
            confidence = staged.confidence,
            review_status = staged.review_status,
            project_branch_id = staged.project_branch_id"""
    name_assignments = f"""canonical_name = staged.canonical_name,
            aliases = {aliases_clause},
            archived_at = {revive_clause}"""
    properties_assignments = f"""entity_type = staged.entity_type,
            properties = CAST(staged.merged_properties AS {properties_type})"""
    assignments = {
        "run": run_assignments,
        "audit": audit_assignments,
        "name": name_assignments,
        "properties": properties_assignments,
    }
    masks = (
        tuple(group for bit, group in ((1, "name"), (2, "properties"), (4, "audit")) if mask & bit)
        for mask in range(1, 8)
    )
    clauses: list[str] = []
    for enabled in masks:
        set_clause = ",\n            ".join(assignments[group] for group in ("run", *enabled))
        predicate = " AND ".join(
            f"staged.{group}_changed IS {'TRUE' if group in enabled else 'FALSE'}"
            for group in ("name", "properties", "audit")
        )
        clauses.append(
            f"""
            WHEN MATCHED AND {predicate}
            THEN UPDATE SET {set_clause}
            """
        )
    return f"""
        MERGE INTO entities AS entity
        USING (
            SELECT staged.*, changes.name_changed, changes.properties_changed,
                   changes.audit_changed, changes.merged_properties
            FROM {_STAGE_TABLE} AS staged
            JOIN {_CHANGES_TABLE} AS changes ON changes.id = staged.id
            WHERE changes.name_changed OR changes.properties_changed OR changes.audit_changed
        ) AS staged
        ON entity.id = staged.id
           AND entity.project_id = staged.project_id
           AND entity.tenant_id IS NOT DISTINCT FROM staged.tenant_id
           AND {
        same_scope_sql(
            "entity.project_branch_id",
            "staged.project_branch_id",
            left_table="entities",
            right_table=_STAGE_TABLE,
        )
    }
        {"".join(clauses)}
        """


def _record_updated_branch_changes(
    session: Session, *, values: list[dict[str, Any]], changed: set[uuid.UUID]
) -> None:
    """Log changed entities the way the ORM path's flush hook logs dirty ones."""

    from backend.modules.project_branches.branches import record_branch_changes_bulk

    record_branch_changes_bulk(
        session,
        project_id=values[0]["project_id"],
        tenant_id=values[0]["tenant_id"],
        rows=[
            {
                "resource_kind": "entity",
                "resource_id": value["id"],
                "display_name": value["canonical_name"],
                "change_type": "updated",
                "details": {
                    "source": "tabular_materialization",
                    "entity_type": value["entity_type"],
                    "source_asset_kind": value["source_asset_kind"],
                    "source_asset_id": value["source_asset_id"],
                    "materialized_at": value["updated_at"].isoformat(),
                },
            }
            for value in values
            if value["id"] in changed
        ],
    )


__all__ = ["persist_existing_tabular_entity_updates"]
