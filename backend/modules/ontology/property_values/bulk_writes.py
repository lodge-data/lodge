"""Set-based persistence primitives for ontology typed property values."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

from psycopg2.errors import UniqueViolation
from sqlalchemy import delete, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col

from backend.core.clients.pool_headroom import per_thread_pool_headroom
from backend.core.io.postgres_copy import copy_insert_text_rows
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    selected_branch_scope,
)
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.ontology.property_values.write_metrics import property_write_operation

logger = logging.getLogger(__name__)

_VALUE_WRITE_CHUNK = 1_000

_VALUE_COLUMNS = (
    "id",
    "created_at",
    "updated_at",
    "tenant_id",
    "project_id",
    "project_branch_id",
    "target_kind",
    "entity_id",
    "relationship_id",
    "property_name",
    "value_type",
    "raw_text",
    "value_text",
    "value_number",
    "value_boolean",
    "value_date",
    "value_timestamp",
    "parse_status",
)
_VALUE_DELTA_COLUMNS = (
    "value_type",
    "raw_text",
    "value_text",
    "value_number",
    "value_boolean",
    "value_date",
    "value_timestamp",
    "parse_status",
)


#: Fan the set-based new-entity value inserts across this many connections.
#: The inserts are pure INSERT..SELECT with explicit scope parameters (no
#:  ambient session state), and index maintenance on
#: ``ontology_property_values`` is per-backend CPU-bound, so distinct
#: entity-id shards scale near-linearly until page-split contention.
#: Below this many entities the extra connections cost more than they save.
_NEW_VALUE_PARALLEL_THRESHOLD = 20_000
_DEFINITION_MATCHES_ENTITY_BRANCH = same_scope_sql(
    "definition.project_branch_id",
    "entity.project_branch_id",
    left_table="ontology_property_definitions",
    right_table="entities",
)
_ENTITY_IN_SCOPE = same_scope_sql(
    "entity.project_branch_id", ":project_branch_id", left_table="entities"
)


def value_insert_shard_count(session: Session, *, requested: int) -> int:
    """Bound the requested shard fan-out by what the session's pool can lend.

    Each shard needs its own connection while the caller keeps holding its
    own, so a pool with fewer than two spare connections cannot run even two
    shards side by side; anything below two collapses to the caller's
    session so a worker deployed with a one-connection pool never waits on a
    checkout that cannot succeed. The headroom is this thread's share, so
    sibling runs in the same process cannot jointly oversubscribe the pool.
    """

    shard_count = min(max(1, requested), per_thread_pool_headroom(session))
    return shard_count if shard_count >= 2 else 1


def parallel_insert_values_for_new_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID],
    project_branch_id: uuid.UUID | None,
) -> int:
    """Run both set-based new-entity value lanes, sharded across connections.

    Each worker opens its own connection from the session's engine and
    commits independently. That is safe here and only here: the rows are
    plain inserts for entities that have no typed rows yet, a crashed
    partial write is reconciled by the retry's existing-entity upsert path
    (ON CONFLICT on (entity_id, property_name, branch)), and the run is not
    marked complete until every shard returns. The fan-out is bounded by
    the pool's spare connections; below two the lanes run on the caller's
    session instead.
    """

    ids = entity_ids if isinstance(entity_ids, list) else list(entity_ids)
    if not ids:
        return 0
    if len(ids) >= _NEW_VALUE_PARALLEL_THRESHOLD:
        from backend.config import settings

        shard_count = value_insert_shard_count(
            session, requested=int(settings.materialization_value_insert_workers)
        )
        if shard_count >= 2:
            return _insert_values_for_new_entities_sharded(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                entity_ids=ids,
                project_branch_id=project_branch_id,
                shard_count=shard_count,
            )
        logger.debug(
            "new-entity value inserts for %d entities run on the caller's session: "
            "pool cannot lend %d shard connections",
            len(ids),
            settings.materialization_value_insert_workers,
        )
    return insert_simple_text_values_for_new_entities(
        session, tenant_id=tenant_id, project_id=project_id, entity_ids=ids
    ) + insert_strict_number_values_for_new_entities(
        session, tenant_id=tenant_id, project_id=project_id, entity_ids=ids
    )


def _insert_values_for_new_entities_sharded(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: list[uuid.UUID],
    project_branch_id: uuid.UUID | None,
    shard_count: int,
) -> int:
    engine = session.get_bind().engine
    shards = [entity_ids[index::shard_count] for index in range(shard_count)]

    def _run_shard(shard: list[uuid.UUID]) -> int:
        if not shard:
            return 0
        with engine.connect() as connection:
            with Session(bind=connection) as shard_session:
                # The lanes read the ambient branch var; pin it in this
                # thread so worker threads match the caller's scope.
                with selected_branch_scope(project_branch_id):
                    changed = insert_simple_text_values_for_new_entities(
                        shard_session,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        entity_ids=shard,
                    )
                    changed += insert_strict_number_values_for_new_entities(
                        shard_session,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        entity_ids=shard,
                    )
                shard_session.commit()
                return changed

    with ThreadPoolExecutor(max_workers=shard_count) as pool:
        return sum(pool.map(_run_shard, shards))


def insert_missing_property_values(
    session: Session,
    *,
    values: Sequence[Mapping[str, Any]],
) -> None:
    """COPY rows absent from the caller's read; reconcile concurrent inserts."""
    if not values:
        return
    # Keep each bounded batch near the typed filter indexes' property/value
    # order. Existing-value upserts retain their independent delta path.
    ordered = sorted(
        values,
        key=lambda row: (
            row["property_name"],
            row["value_number"] if row["value_number"] is not None else 0,
            row["value_boolean"] or False,
            row["value_text"] or "",
        ),
    )
    try:
        # The caller's page transaction still owns commit/fencing. A competing
        # insert only rolls back this COPY, preserving earlier page work.
        with session.begin_nested():
            with property_write_operation("insert_parsed") as operation:
                operation.rows = copy_insert_text_rows(
                    session,
                    table_name="ontology_property_values",
                    column_names=_VALUE_COLUMNS,
                    rows=[tuple(row[column] for column in _VALUE_COLUMNS) for row in ordered],
                )
    except (UniqueViolation, IntegrityError) as exc:
        if getattr(getattr(exc, "orig", exc), "pgcode", None) != "23505":
            raise
        # A rival may have written a different value since the read. DO NOTHING
        # would lose this update; retain the canonical delta conflict handling.
        upsert_property_values(session, values=values)


def upsert_property_values(
    session: Session,
    *,
    values: Sequence[Mapping[str, Any]],
) -> None:
    """COPY typed values into one staging table and upsert set-wise."""

    if not values:
        return
    columns = ", ".join(_VALUE_COLUMNS)
    stored_delta_columns = ", ".join(
        f"ontology_property_values.{column}" for column in _VALUE_DELTA_COLUMNS
    )
    incoming_delta_columns = ", ".join(f"EXCLUDED.{column}" for column in _VALUE_DELTA_COLUMNS)
    with property_write_operation("stage_create"):
        session.execute(
            text(
                "CREATE TEMP TABLE _pv_stage "
                "(LIKE ontology_property_values INCLUDING DEFAULTS) "
                "ON COMMIT DROP"
            )
        )
    try:
        with property_write_operation("stage_copy") as operation:
            operation.rows = copy_insert_text_rows(
                session,
                table_name="_pv_stage",
                column_names=list(_VALUE_COLUMNS),
                rows=[tuple(row[column] for column in _VALUE_COLUMNS) for row in values],
            )
        with property_write_operation("upsert") as operation:
            result = session.execute(
                text(
                    f"""
                    INSERT INTO ontology_property_values ({columns})
                    SELECT {columns} FROM _pv_stage
                    ON CONFLICT (entity_id, property_name, project_branch_id)
                        WHERE entity_id IS NOT NULL
                    DO UPDATE SET
                        value_type = EXCLUDED.value_type,
                        raw_text = EXCLUDED.raw_text,
                        value_text = EXCLUDED.value_text,
                        value_number = EXCLUDED.value_number,
                        value_boolean = EXCLUDED.value_boolean,
                        value_date = EXCLUDED.value_date,
                        value_timestamp = EXCLUDED.value_timestamp,
                        parse_status = EXCLUDED.parse_status,
                        updated_at = EXCLUDED.updated_at
                    WHERE ({stored_delta_columns}) IS DISTINCT FROM ({incoming_delta_columns})
                    """
                )
            )
            operation.rows = max(cast(Any, result).rowcount or 0, 0)
    finally:
        with property_write_operation("stage_drop"):
            session.execute(text("DROP TABLE IF EXISTS _pv_stage"))


def delete_property_value_ids(
    session: Session,
    *,
    row_ids: Sequence[uuid.UUID],
) -> None:
    for start in range(0, len(row_ids), _VALUE_WRITE_CHUNK):
        with property_write_operation("delete") as operation:
            result = session.execute(
                delete(OntologyPropertyValue).where(
                    col(OntologyPropertyValue.id).in_(row_ids[start : start + _VALUE_WRITE_CHUNK])
                )
            )
            operation.rows = max(cast(Any, result).rowcount or 0, 0)


def insert_simple_text_values_for_new_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID],
) -> int:
    """Project unaliased string/URL values directly from entity JSON."""

    if not entity_ids:
        return 0
    # These entity ids were inserted by the current materialization batch and
    # cannot have typed rows yet. An ON CONFLICT probe therefore pays to search
    # the unique index once per value for an impossible collision; at millions
    # of values that redundant check dominates the finalization wall clock.
    with property_write_operation("insert_text") as operation:
        result = session.execute(
            text(
                f"""
                INSERT INTO ontology_property_values (
                    id, created_at, updated_at, tenant_id, project_id,
                    project_branch_id, target_kind, entity_id, relationship_id,
                    property_name, value_type, raw_text, value_text,
                    value_number, value_boolean, value_date, parse_status
                )
                SELECT
                    gen_random_uuid(), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                    entity.tenant_id, entity.project_id, entity.project_branch_id,
                    'entity', entity.id, NULL,
                    property.key, definition.value_type,
                    property.value #>> '{{}}',
                    NULLIF(btrim(property.value #>> '{{}}'), ''),
                    NULL, NULL, NULL,
                    CASE WHEN btrim(property.value #>> '{{}}') = ''
                         THEN 'unparsed' ELSE 'parsed' END
                FROM entities AS entity
                CROSS JOIN LATERAL jsonb_each(entity.properties::jsonb) AS property(key, value)
                JOIN ontology_property_definitions AS definition
                  ON definition.project_id = entity.project_id
                 AND definition.tenant_id IS NOT DISTINCT FROM entity.tenant_id
                 AND {_DEFINITION_MATCHES_ENTITY_BRANCH}
                 AND definition.name = property.key
                WHERE entity.id = ANY(:entity_ids)
                  AND entity.project_id = :project_id
                  AND entity.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND {_ENTITY_IN_SCOPE}
                  AND definition.value_type IN ('string', 'url')
                  AND definition.value_aliases = '{{}}'::jsonb
                  AND jsonb_typeof(property.value) = 'string'
                  AND property.value #>> '{{}}' <> ''
                """
            ),
            {
                "entity_ids": list(entity_ids),
                "project_id": project_id,
                "tenant_id": tenant_id,
                "project_branch_id": current_project_branch_id(),
            },
        )
        operation.rows = max(cast(Any, result).rowcount or 0, 0)
    return max(cast(Any, result).rowcount or 0, 0)


# Only decimal literals with a leading digit match the canonical token parser
# and SQL float8 casting. Exponents and leading-dot fractions must use Python:
# _parse_number("1e3") is 1, and _parse_number(".5") is 5. The length bound
# prevents float8 overflow; oversized tokens retain the canonical fallback.
_STRICT_NUMBER_SQL_RE = r"^[+-]?[0-9]+(\.[0-9]+)?$"
_STRICT_NUMBER_MAX_LENGTH = 32


def insert_strict_number_values_for_new_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID],
) -> int:
    """Project clean numeric string values set-wise, like the text fast path.

    Number columns dominate wide stat tables (a 1M-row table with a dozen
    numeric properties is 12M typed rows), and parsing them one value at a
    time in Python is GIL-bound minutes. Values matching the strict literal
    shape cast identically in SQL; anything else (currency, percent,
    embedded text, aliases) still goes through the Python parser.
    """

    if not entity_ids:
        return 0
    # NUMERIC must receive the shortest float text, as Python COPY does. A
    # direct float8-to-numeric cast rounds to 15 significant decimal digits.
    with property_write_operation("insert_number") as operation:
        result = session.execute(
            text(
                f"""
                INSERT INTO ontology_property_values (
                    id, created_at, updated_at, tenant_id, project_id,
                    project_branch_id, target_kind, entity_id, relationship_id,
                    property_name, value_type, raw_text, value_text,
                    value_number, value_boolean, value_date, parse_status
                )
                SELECT
                    gen_random_uuid(), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                    entity.tenant_id, entity.project_id, entity.project_branch_id,
                    'entity', entity.id, NULL,
                    property.key, definition.value_type,
                    property.value #>> '{{}}',
                    btrim(property.value #>> '{{}}'),
                    (btrim(property.value #>> '{{}}'))::float8::text::numeric,
                    NULL, NULL,
                    'parsed'
                FROM entities AS entity
                CROSS JOIN LATERAL jsonb_each(entity.properties::jsonb) AS property(key, value)
                JOIN ontology_property_definitions AS definition
                  ON definition.project_id = entity.project_id
                 AND definition.tenant_id IS NOT DISTINCT FROM entity.tenant_id
                 AND {_DEFINITION_MATCHES_ENTITY_BRANCH}
                 AND definition.name = property.key
                WHERE entity.id = ANY(:entity_ids)
                  AND entity.project_id = :project_id
                  AND entity.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND {_ENTITY_IN_SCOPE}
                  AND definition.value_type = 'number'
                  AND jsonb_typeof(property.value) = 'string'
                  AND length(btrim(property.value #>> '{{}}')) <= :number_max_length
                  AND btrim(property.value #>> '{{}}') ~ :number_shape
                """
            ),
            {
                "entity_ids": list(entity_ids),
                "project_id": project_id,
                "tenant_id": tenant_id,
                "project_branch_id": current_project_branch_id(),
                "number_shape": _STRICT_NUMBER_SQL_RE,
                "number_max_length": _STRICT_NUMBER_MAX_LENGTH,
            },
        )
        operation.rows = max(cast(Any, result).rowcount or 0, 0)
    return max(cast(Any, result).rowcount or 0, 0)


def new_entities_require_canonical_property_parser(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID],
) -> bool:
    """Return whether any populated value is outside the SQL text fast path."""

    if not entity_ids:
        return False
    return bool(
        session.scalar(
            text(
                f"""
                SELECT EXISTS (
                    SELECT 1
                    FROM entities AS entity
                    CROSS JOIN LATERAL jsonb_each(entity.properties::jsonb) AS property(key, value)
                    JOIN ontology_property_definitions AS definition
                      ON definition.project_id = entity.project_id
                     AND definition.tenant_id IS NOT DISTINCT FROM entity.tenant_id
                     AND {_DEFINITION_MATCHES_ENTITY_BRANCH}
                     AND definition.name = property.key
                    WHERE entity.id = ANY(:entity_ids)
                      AND entity.project_id = :project_id
                      AND entity.tenant_id IS NOT DISTINCT FROM :tenant_id
                      AND {_ENTITY_IN_SCOPE}
                      AND property.value <> 'null'::jsonb
                      AND NOT (
                          definition.value_type IN ('string', 'url')
                          AND definition.value_aliases = '{{}}'::jsonb
                          AND jsonb_typeof(property.value) = 'string'
                      )
                      AND NOT (
                          definition.value_type = 'number'
                          AND jsonb_typeof(property.value) = 'string'
                          AND length(btrim(property.value #>> '{{}}')) <= :number_max_length
                          AND btrim(property.value #>> '{{}}') ~ :number_shape
                      )
                )
                """
            ),
            {
                "entity_ids": list(entity_ids),
                "project_id": project_id,
                "tenant_id": tenant_id,
                "project_branch_id": current_project_branch_id(),
                "number_shape": _STRICT_NUMBER_SQL_RE,
                "number_max_length": _STRICT_NUMBER_MAX_LENGTH,
            },
        )
    )


__all__ = [
    "delete_property_value_ids",
    "insert_missing_property_values",
    "new_entities_require_canonical_property_parser",
    "parallel_insert_values_for_new_entities",
    "upsert_property_values",
    "insert_simple_text_values_for_new_entities",
    "value_insert_shard_count",
]
