"""Restore missing row lineage from the contributions observed by this run.

A row's lineage is one ``asset_edges`` row per (table, entity, row locator)
plus one ``asset_edge_snapshots`` pin per source snapshot that observed it.
The pin, not the edge, is the exact snapshot evidence. Pinning the snapshot's
transaction into the edge locator instead wrote a new edge for every row on
every re-ingest of the table.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator, Sequence
from typing import Any, cast

from sqlalchemy import null, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql, same_scope_sql
from backend.models.assets.edges import AssetEdge, AssetEdgeSnapshot, EmitterEnvelope
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.lineage.registry import validate_edge_type
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_write,
)

#: Columns of a selected row that belong to its snapshot pin, not its edge.
_PIN_COLUMNS = ("transaction_id", "materialization_run_id", "pin_metadata")
_ROW_TABLE = "entity_tabular_contributions"
#: Observed rows checked per lineage statement. A cold row costs
#: around a millisecond of index reads, so a page is seconds.
LINEAGE_PAGE_ROWS = 5_000


def row_edge_match_sql(edge: str, row: str, *, row_table: str) -> str:
    """The row edge of ``row`` (a tabular contribution shape) in its own scope.

    ``row`` exposes tenant_id, project_branch_id, datatable_id, entity_id,
    row_key and identity_values. The edge locator is the row locator alone.
    """

    scope = same_scope_sql(
        f"{edge}.project_branch_id",
        f"{row}.project_branch_id",
        left_table="asset_edges",
        right_table=row_table,
    )
    return f"""{edge}.tenant_id IS NOT DISTINCT FROM {row}.tenant_id
                  AND {scope}
                  AND {edge}.upstream_kind = 'datatable'
                  AND {edge}.upstream_id = {row}.datatable_id
                  AND {edge}.downstream_kind = 'entity'
                  AND {edge}.downstream_id = {row}.entity_id
                  AND {edge}.edge_type = 'produces'
                  AND {edge}.locator =
                      jsonb_build_object('row_key', {row}.row_key,
                                         'identity', {row}.identity_values)
                  AND {edge}.downstream_locator IS NULL"""


def row_lineage_missing_sql(row: str, *, row_table: str) -> str:
    """True when ``row`` lacks its row edge, or its edge lacks the row's snapshot pin."""

    return f"""NOT EXISTS (
                SELECT 1 FROM asset_edges existing
                WHERE {row_edge_match_sql("existing", row, row_table=row_table)}
                  AND (
                    {row}.source_transaction_id IS NULL
                    OR EXISTS (
                        SELECT 1 FROM asset_edge_snapshots pin
                        WHERE pin.edge_id = existing.id
                          AND pin.transaction_id = {row}.source_transaction_id
                    )
                  )
              )"""


def write_tabular_entity_lineage_from_contributions(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    entity_type: str,
    emitter: EmitterEnvelope,
    generation: uuid.UUID | None = None,
    contribution_ids: Sequence[uuid.UUID] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> int:
    """Insert missing row edges and snapshot pins, without rewriting intact outputs.

    A reused contribution retains its original producing run. Membership in
    this run's observed output ledger, rather than that producing run ID,
    selects the evidence to check. Small batches supply their bounded IDs;
    deferred writes use the exact scratch generation. Returns the number of
    edges plus snapshot pins written.

    The evidence is read and written one page of observed rows at a time, so
    no statement grows with the table. One statement over a whole
    large table can outlive the 10-minute statement budget on every
    attempt. ``progress`` is called with (rows checked, rows
    total) after each page.
    """
    if (generation is None) == (contribution_ids is None):
        raise ValueError("lineage requires exactly one observed contribution scope")
    if contribution_ids is not None and not contribution_ids:
        return 0
    if session.get_bind().dialect.name != "postgresql":
        raise RuntimeError("set-based tabular lineage requires PostgreSQL")
    validate_edge_type(session, "produces", tenant_id=run.tenant_id)

    source = """unnest(CAST(:contribution_ids AS uuid[])) selected(id)
            JOIN LATERAL (
                SELECT * FROM entity_tabular_contributions candidate
                WHERE candidate.id = selected.id OFFSET 0
            ) contribution ON TRUE"""
    if generation is not None:
        # Keep the observed ledger as the driver. The lateral lookup cannot
        # become a whole-mapping scan when a delta observes only a few rows.
        # The ordinal window is the ledger's primary key, so a page is an
        # index range, never a scan of the generation.
        source = """(
            SELECT contribution_id, entity_id, row_key
            FROM tabular_materialization_run_entities
            WHERE run_id = :run_id AND generation = :generation
              AND ordinal >= :first_ordinal AND ordinal < :end_ordinal
        ) observed
        JOIN LATERAL (
            SELECT * FROM entity_tabular_contributions candidate
            WHERE candidate.id = observed.contribution_id
              AND candidate.entity_id = observed.entity_id
              AND candidate.row_key = observed.row_key OFFSET 0
        ) contribution ON TRUE"""
    # The current emitter is valid only for evidence produced by this run.
    # Retained evidence uses its durable producing run and actor instead.
    emitter_metadata = dict(emitter.extra or {})
    if emitter.tool_name is not None:
        emitter_metadata["emitter_tool_name"] = emitter.tool_name
    if emitter.turn_index is not None:
        emitter_metadata["emitter_turn_index"] = emitter.turn_index
    if emitter.run_id is not None:
        emitter_metadata["emitter_run_id"] = str(emitter.run_id)
    statement = text(
        f"""
            WITH selected (
                id, created_at, updated_at, tenant_id, project_branch_id,
                upstream_kind, upstream_id, downstream_kind, downstream_id,
                edge_type, edge_metadata, locator, downstream_locator,
                emitter_kind, model_id, conversation_id, created_by,
                transaction_id, materialization_run_id, pin_metadata
            ) AS (
            SELECT
                gen_random_uuid(), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                contribution.tenant_id, contribution.project_branch_id,
                'datatable', contribution.datatable_id, 'entity', contribution.entity_id,
                'produces',
                attribution.metadata,
                jsonb_build_object('row_key', contribution.row_key,
                                   'identity', contribution.identity_values),
                NULL,
                CASE WHEN producer.id = :run_id THEN :emitter_kind ELSE 'system' END,
                CASE WHEN producer.id = :run_id THEN CAST(:model_id AS varchar) END,
                CASE WHEN producer.id = :run_id THEN CAST(:conversation_id AS uuid) END,
                CASE WHEN producer.id = :run_id THEN CAST(:created_by AS uuid)
                     ELSE producer.actor_id END,
                contribution.source_transaction_id,
                producer.id,
                attribution.metadata
            FROM {source}
            JOIN data_tables source_table ON source_table.id = contribution.datatable_id
             AND source_table.project_id = contribution.project_id
             AND source_table.tenant_id IS NOT DISTINCT FROM contribution.tenant_id
             AND ({main_owned_sql("source_table", table="data_tables")}
                  OR {
            same_scope_sql(
                "source_table.project_branch_id",
                "contribution.project_branch_id",
                left_table="data_tables",
                right_table="entity_tabular_contributions",
            )
        })
            JOIN tabular_ontology_materialization_runs producer
              ON producer.id = contribution.materialization_run_id
             AND producer.project_id = contribution.project_id
             AND producer.tenant_id IS NOT DISTINCT FROM contribution.tenant_id
             AND {
            same_scope_sql(
                "producer.project_branch_id",
                "contribution.project_branch_id",
                left_table="tabular_ontology_materialization_runs",
                right_table="entity_tabular_contributions",
            )
        }
             AND producer.mapping_id = contribution.mapping_id
             AND producer.datatable_id = contribution.datatable_id
            JOIN entities entity ON entity.id = contribution.entity_id
             AND entity.project_id = contribution.project_id
             AND entity.tenant_id IS NOT DISTINCT FROM contribution.tenant_id
             AND {
            same_scope_sql(
                "entity.project_branch_id",
                "contribution.project_branch_id",
                left_table="entities",
                right_table="entity_tabular_contributions",
            )
        }
             AND entity.entity_type = :entity_type
             AND entity.archived_at IS NULL
            CROSS JOIN LATERAL (
                SELECT (CASE WHEN producer.id = :run_id THEN CAST(:emitter_metadata AS jsonb)
                    ELSE '{{}}'::jsonb END) || jsonb_build_object(
                    'mapping_id', contribution.mapping_id::text,
                    'materialization_run_id', producer.id::text,
                    'source_transaction_id', contribution.source_transaction_id::text,
                    'entity_type', :entity_type
                ) AS metadata
            ) attribution
            WHERE contribution.project_id = :project_id
              AND {
            same_scope_sql(
                "contribution.project_branch_id",
                ":branch_id",
                left_table="entity_tabular_contributions",
            )
        }
              AND contribution.mapping_id = :mapping_id
              AND contribution.datatable_id = :datatable_id
              AND contribution.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND contribution.relationship_id IS NULL
              AND contribution.error IS NULL
              AND {
            row_lineage_missing_sql("contribution", row_table="entity_tabular_contributions")
        }
            ) SELECT * FROM selected
            """
    )
    params = {
        "run_id": run.id,
        "generation": generation,
        "project_id": run.project_id,
        "branch_id": run.project_branch_id,
        "mapping_id": run.mapping_id,
        "datatable_id": run.datatable_id,
        "tenant_id": run.tenant_id,
        "entity_type": entity_type,
        "emitter_metadata": json.dumps(emitter_metadata, default=str),
        "emitter_kind": emitter.emitter_kind,
        "model_id": emitter.model_id,
        "conversation_id": emitter.conversation_id,
        "created_by": emitter.user_id or run.actor_id,
    }
    pages = (
        _ledger_pages(session, run_id=run.id, generation=generation)
        if generation is not None
        else _id_pages(list(contribution_ids or ()))
    )
    count = 0
    checked = 0
    for page_params, page_rows, total in pages:
        selected = [
            dict(row) for row in session.execute(statement, {**params, **page_params}).mappings()
        ]
        if selected:
            count += _insert_row_edges(session, selected)
            count += _insert_snapshot_pins(session, selected)
        checked += page_rows
        if progress is not None:
            progress(checked, total)
    return count


def _ledger_pages(
    session: Session, *, run_id: uuid.UUID, generation: uuid.UUID
) -> Iterator[tuple[dict[str, Any], int, int]]:
    """Ordinal windows of LINEAGE_PAGE_ROWS over one observed-output generation.

    Ordinals are dense from the generation's first one (``next_entity_ordinal``
    appends max + 1), so ordinal arithmetic is the row count.
    """

    first, last = session.execute(
        text(
            """
            SELECT min(ordinal), max(ordinal)
            FROM tabular_materialization_run_entities
            WHERE run_id = :run_id AND generation = :generation
            """
        ),
        {"run_id": run_id, "generation": generation},
    ).one()
    if first is None:
        return
    first, stop = int(first), int(last) + 1
    total = stop - first
    for start in range(first, stop, LINEAGE_PAGE_ROWS):
        end = min(start + LINEAGE_PAGE_ROWS, stop)
        yield {"first_ordinal": start, "end_ordinal": end}, end - start, total


def _id_pages(
    contribution_ids: list[uuid.UUID],
) -> Iterator[tuple[dict[str, Any], int, int]]:
    total = len(contribution_ids)
    for start in range(0, total, LINEAGE_PAGE_ROWS):
        page = contribution_ids[start : start + LINEAGE_PAGE_ROWS]
        yield {"contribution_ids": page}, len(page), total


def _insert_row_edges(session: Session, selected: list[dict[str, Any]]) -> int:
    """Insert each row edge that does not exist yet; an existing one is kept."""

    values = [
        {
            **{key: value for key, value in row.items() if key not in _PIN_COLUMNS},
            "downstream_locator": null(),
        }
        for row in selected
    ]
    with materialization_input_write(session, "asset_edge", (value["id"] for value in values)):
        try:
            result = session.execute(
                insert(cast(Any, AssetEdge).__table__)
                .values(values)
                .on_conflict_do_nothing(constraint="uq_asset_edge_endpoints_type")
            )
        except DBAPIError:
            # SQLAlchemy's exception includes the complete per-row
            # locators. Persist only a value-free worker failure.
            raise RuntimeError("Materialization lineage write was refused") from None
    return max(int(getattr(result, "rowcount", 0) or 0), 0)


def _insert_snapshot_pins(session: Session, selected: list[dict[str, Any]]) -> int:
    """Pin each row's source snapshot on the row edge it now has."""

    pinned = [row for row in selected if row["transaction_id"] is not None]
    if not pinned:
        return 0
    payload = json.dumps(
        [
            {
                "ordinal": ordinal,
                "tenant_id": row["tenant_id"],
                "project_branch_id": row["project_branch_id"],
                "datatable_id": row["upstream_id"],
                "entity_id": row["downstream_id"],
                "row_key": row["locator"]["row_key"],
                "identity_values": row["locator"]["identity"],
            }
            for ordinal, row in enumerate(pinned)
        ],
        default=str,
    )
    # One edge per row scope; the oldest wins when Main has a twin under a
    # merged member's label, so every snapshot pins the same edge.
    edge_ids = {
        ordinal: edge_id
        for ordinal, edge_id in session.execute(
            text(
                f"""
                SELECT DISTINCT ON (observed.ordinal) observed.ordinal, edge.id
                FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS observed(
                    ordinal integer, tenant_id uuid, project_branch_id uuid,
                    datatable_id uuid, entity_id uuid, row_key text, identity_values jsonb
                )
                JOIN asset_edges edge
                  ON {row_edge_match_sql("edge", "observed", row_table=_ROW_TABLE)}
                ORDER BY observed.ordinal, edge.created_at, edge.id
                """
            ),
            {"rows": payload},
        ).all()
    }
    values = [
        {
            "tenant_id": row["tenant_id"],
            "edge_id": edge_ids[ordinal],
            "transaction_id": row["transaction_id"],
            "materialization_run_id": row["materialization_run_id"],
            "edge_metadata": row["pin_metadata"],
            "emitter_kind": row["emitter_kind"],
            "model_id": row["model_id"],
            "conversation_id": row["conversation_id"],
            "created_by": row["created_by"],
        }
        for ordinal, row in enumerate(pinned)
        if ordinal in edge_ids
    ]
    if len(values) != len(pinned):
        raise RuntimeError("Materialization lineage pin has no row edge")
    with materialization_input_write(session, "asset_edge", edge_ids.values()):
        try:
            result = session.execute(
                insert(cast(Any, AssetEdgeSnapshot).__table__)
                .values(values)
                .on_conflict_do_nothing(index_elements=["edge_id", "transaction_id"])
            )
        except DBAPIError:
            raise RuntimeError("Materialization lineage write was refused") from None
    return max(int(getattr(result, "rowcount", 0) or 0), 0)
