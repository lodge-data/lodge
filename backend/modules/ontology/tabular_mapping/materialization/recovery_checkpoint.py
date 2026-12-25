"""Bounded, read-only checks of retained source-to-entity checkpoint bindings."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_filter_key,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import require_scope


@dataclass(frozen=True)
class RetainedBindingPage:
    """Observed bindings, not a completion certificate or permission to write.

    The recovery worker must still verify entity properties, claims, graph and
    derived outputs, and fence these revisions before publishing completion.
    """

    rows: tuple[dict, ...]
    next_ordinal: int
    complete: bool


_CONTRIBUTION_SCOPE = same_scope_sql(
    "c.project_branch_id", ":branch", left_table="entity_tabular_contributions"
)

_QUERY = text(f"""
WITH page AS MATERIALIZED (
 SELECT * FROM tabular_materialization_run_entities
 WHERE run_id=:checkpoint AND generation=:scratch AND ordinal>=:start
 ORDER BY ordinal LIMIT :limit
)
SELECT l.*, p.payload, c.updated_at AS contribution_revision,
       e.updated_at AS entity_revision,
       (NOT EXISTS (SELECT 1 FROM tabular_materialization_run_entities prior
          WHERE prior.run_id=l.run_id AND prior.generation=l.generation
          AND prior.entity_id=l.entity_id AND prior.ordinal<l.ordinal)
        AND NOT EXISTS (SELECT 1 FROM tabular_materialization_run_entities prior
          WHERE prior.run_id=l.run_id AND prior.generation=l.generation
          AND prior.row_key=l.row_key AND prior.ordinal<l.ordinal)) AS unique_binding,
       (c.id IS NOT NULL AND c.entity_id=l.entity_id AND c.row_key=l.row_key
        AND c.identity_values=l.identity_filter
        AND c.source_columns=p.payload-:shadow_key
        AND c.source_transaction_id=:source
        AND c.relationship_id IS NULL AND c.relationship_key IS NULL AND c.error IS NULL
        AND c.mapping_id=:mapping AND c.datatable_id=:table
        AND c.project_id=:project AND c.tenant_id IS NOT DISTINCT FROM :tenant
        AND {_CONTRIBUTION_SCOPE}
       ) AS contribution_matches,
       (e.id IS NOT NULL AND e.project_id=:project
        AND e.tenant_id IS NOT DISTINCT FROM :tenant
        AND {same_scope_sql("e.project_branch_id", ":branch", left_table="entities")}
       ) AS entity_in_scope
FROM page l
LEFT JOIN tabular_materialization_prepared_rows p
 ON p.run_id=l.run_id AND p.generation=:prepared AND p.ordinal=l.ordinal
LEFT JOIN entity_tabular_contributions c ON c.id=l.contribution_id
LEFT JOIN entities e ON e.id=l.entity_id
ORDER BY l.ordinal
""")


def read_retained_binding_page(
    session, *, mapping, table, plan, start_ordinal, check_cancel, page_size=128
):
    """Validate an exact contiguous page using only the pinned retained payload.

    No source observation scan or entity write is allowed. The caller owns the
    lease and durable progress. Rechecking input pins on every call also rejects
    a stale ORM identity map after another transaction changes the source.
    """
    if (
        type(page_size) is not int
        or not 1 <= page_size <= 2000
        or type(start_ordinal) is not int
        or start_ordinal < 0
        or not callable(check_cancel)
    ):
        raise ValueError("Recovery requires a bounded page and cancellation callback")
    check_cancel()
    session.refresh(mapping)
    session.refresh(table)
    require_scope(mapping, table)
    count = plan.get("prepared_rows")
    if (
        plan.get("version") != 1
        or type(count) is not int
        or count <= 0
        or start_ordinal > count
        or plan.get("mapping_fingerprint") != mapping_content_fingerprint(mapping)
        or plan.get("schema_fingerprint") != mapping.schema_fingerprint
        or plan.get("source_transaction_id") != str(table.live_transaction_id)
    ):
        raise ValueError("Recovery inputs differ from the pinned checkpoint")
    checkpoint_id = UUID(plan["checkpoint_run_id"])
    checkpoint = session.get(
        TabularOntologyMaterializationRun, checkpoint_id, populate_existing=True
    )
    preparation = session.get(
        TabularMaterializationPreparationCursor, checkpoint_id, populate_existing=True
    )
    cursor = session.get(TabularMaterializationRunCursor, checkpoint_id, populate_existing=True)
    if (
        checkpoint is None
        or checkpoint.status not in {"failed", "cancelled"}
        or checkpoint.lease_token is not None
        or (
            checkpoint.mapping_id,
            checkpoint.datatable_id,
            checkpoint.project_id,
            checkpoint.tenant_id,
            checkpoint.project_branch_id,
            checkpoint.source_transaction_id,
        )
        != (
            mapping.id,
            table.id,
            mapping.project_id,
            mapping.tenant_id,
            mapping.project_branch_id,
            table.live_transaction_id,
        )
        or preparation is None
        or cursor is None
        or not preparation.preparation_complete
        or preparation.aggregation != "time_series"
        or preparation.prepared_row_count != count
        or cursor.rows_committed != count
        or cursor.failure_count
        or cursor.failure_samples
        or cursor.restart_cleanup_pending
        or str(preparation.generation) != plan.get("prepared_generation")
        or str(cursor.scratch_generation) != plan.get("scratch_generation")
        or preparation.stream_fingerprint != plan.get("preparation_fingerprint")
        or cursor.stream_fingerprint != plan.get("stream_fingerprint")
    ):
        raise ValueError("Retained checkpoint was lost, changed, or is still active")
    params = dict(
        checkpoint=checkpoint_id,
        scratch=UUID(plan["scratch_generation"]),
        prepared=UUID(plan["prepared_generation"]),
        start=start_ordinal,
        limit=page_size,
        shadow_key=PREPARED_TIME_SERIES_SHADOWS,
        source=table.live_transaction_id,
        mapping=mapping.id,
        table=table.id,
        project=mapping.project_id,
        tenant=mapping.tenant_id,
        branch=mapping.project_branch_id,
    )
    rows = [dict(row) for row in session.execute(_QUERY, params).mappings()]
    expected = min(page_size, count - start_ordinal)
    if len(rows) != expected:
        raise ValueError("Retained entity checkpoint has missing or extra rows")
    for ordinal, row in enumerate(rows, start_ordinal):
        payload, identity = row["payload"], row["identity_filter"]
        if (
            row["ordinal"] != ordinal
            or not row["unique_binding"]
            or not row["contribution_matches"]
            or not row["entity_in_scope"]
            or not isinstance(payload, dict)
            or not isinstance(payload.get(PREPARED_TIME_SERIES_SHADOWS), dict)
            or not isinstance(identity, dict)
            or not identity
            or any(payload.get(key) != value for key, value in identity.items())
            or row["row_key"] != _row_key(table.id, identity)
            or row["identity_filter_key"] != _identity_filter_key(identity)
            or row["is_new"]
            or row["changed"]
            or row["property_purged"]
        ):
            raise ValueError(f"Retained binding does not match current output at ordinal {ordinal}")
    next_ordinal = start_ordinal + len(rows)
    if next_ordinal == count:
        extra = session.execute(
            text("""
            SELECT EXISTS (SELECT 1 FROM tabular_materialization_prepared_rows
             WHERE run_id=:checkpoint AND generation=:prepared AND (ordinal>=:count OR ordinal<0))
            OR EXISTS (SELECT 1 FROM tabular_materialization_run_entities
             WHERE run_id=:checkpoint AND generation=:scratch AND (ordinal>=:count OR ordinal<0))
        """),
            {**params, "count": count},
        ).scalar_one()
        if extra:
            raise ValueError("Retained checkpoint contains outputs outside its pinned size")
    check_cancel()
    return RetainedBindingPage(tuple(rows), next_ordinal, next_ordinal == count)
