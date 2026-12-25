"""Explicit affected-identity scope for incremental materialization cleanup."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause, same_scope_sql
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunKey
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)

KIND_AFFECTED_ROW_KEY = "affected_row_key"
KIND_AFFECTED_ENTITY_ID = "affected_entity_id"
KIND_AFFECTED_SOURCE_REF_ID = "affected_source_ref_id"


def _captured_counts(session: Session, run_id: uuid.UUID, generation: uuid.UUID) -> dict[str, int]:
    counts = dict(
        session.execute(
            text(
                "SELECT kind,count(*) FROM tabular_materialization_run_keys "
                "WHERE run_id=:run_id AND generation=:generation "
                "AND kind IN ('affected_entity_id','affected_source_ref_id') GROUP BY kind"
            ),
            {"run_id": run_id, "generation": generation},
        )
        .tuples()
        .all()
    )
    return {
        "entity_count": counts.get(KIND_AFFECTED_ENTITY_ID, 0),
        "ref_count": counts.get(KIND_AFFECTED_SOURCE_REF_ID, 0),
    }


def cleanup_scope_intact(session: Session, run: TabularOntologyMaterializationRun) -> bool:
    """Require full reconciliation when an earlier attempt's cleanup intent was lost."""
    certificate = ((run.execution_options or {}).get("input_delta") or {}).get("cleanup_scope")
    if certificate is None:
        return True
    if not isinstance(certificate, dict):
        return False
    try:
        generation = uuid.UUID(certificate["capture_generation"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return _captured_counts(session, run.id, generation) == {
        "entity_count": certificate.get("entity_count"),
        "ref_count": certificate.get("ref_count"),
    }


@dataclass(frozen=True)
class AffectedRowScope:
    run_id: uuid.UUID
    generation: uuid.UUID

    def keys(self):
        key = TabularMaterializationRunKey
        return select(col(key.key)).where(
            col(key.run_id) == self.run_id,
            col(key.generation) == self.generation,
            col(key.kind) == KIND_AFFECTED_ROW_KEY,
        )

    def predicate(self, column: Any):
        return column.in_(self.keys())

    def sql(self, row_key_expression: str) -> str:
        """Compose an internal SQL expression; callers supply code, never request input."""
        return (
            "EXISTS (SELECT 1 FROM tabular_materialization_run_keys affected "
            "WHERE affected.run_id = :affected_run_id "
            "AND affected.generation = :affected_generation "
            "AND affected.kind = 'affected_row_key' "
            f"AND affected.key = {row_key_expression})"
        )

    def params(self) -> dict[str, uuid.UUID]:
        return {"affected_run_id": self.run_id, "affected_generation": self.generation}

    def capture_prior_entities(
        self,
        session: Session,
        *,
        mapping_id: uuid.UUID,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        project_branch_id: uuid.UUID | None,
    ) -> None:
        """Retain cleanup intent before contribution deletion, including earlier attempts.

        Source refs are captured separately: merged entities may have untouched
        identity buckets which must survive removal of another source identity.
        """
        run = session.exec(
            select(TabularOntologyMaterializationRun)
            .where(TabularOntologyMaterializationRun.id == self.run_id)
            .with_for_update()
        ).one()
        if not cleanup_scope_intact(session, run):
            raise RuntimeError("incremental cleanup scope was reclaimed; retry full reconciliation")
        session.execute(
            text(
                "WITH affected_sources AS MATERIALIZED ("
                " SELECT source.entity_id, source.identity_values"
                " FROM entity_tabular_contributions source"
                " WHERE source.mapping_id=:mapping_id AND source.project_id=:project_id"
                " AND source.tenant_id IS NOT DISTINCT FROM :tenant_id"
                " AND "
                + same_scope_sql(
                    "source.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_tabular_contributions",
                )
                + " AND source.relationship_id IS NULL AND source.entity_id IS NOT NULL AND "
                + self.sql("source.row_key")
                + "), intent AS ("
                " SELECT 'affected_entity_id' AS kind, entity_id::text AS key FROM affected_sources"
                " UNION SELECT 'affected_source_ref_id', ref.id::text"
                " FROM entity_timeseries_source_refs ref JOIN affected_sources source"
                " ON source.entity_id=ref.entity_id "
                "AND ref.identity_filter @> source.identity_values"
                " WHERE ref.mapping_id=:mapping_id AND ref.project_id=:project_id"
                " AND ref.tenant_id IS NOT DISTINCT FROM :tenant_id"
                " AND "
                + same_scope_sql(
                    "ref.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_timeseries_source_refs",
                )
                + " UNION SELECT kind, key FROM tabular_materialization_run_keys"
                " WHERE run_id=:affected_run_id"
                " AND kind IN ('affected_entity_id', 'affected_source_ref_id')"
                ") INSERT INTO tabular_materialization_run_keys(run_id,generation,kind,key,is_new)"
                " SELECT :affected_run_id,:affected_generation,kind,key,false FROM intent"
                " ON CONFLICT DO NOTHING"
            ),
            {
                **self.params(),
                "mapping_id": mapping_id,
                "project_id": project_id,
                "tenant_id": tenant_id,
                "project_branch_id": project_branch_id,
            },
        )

        plan = dict((run.execution_options or {}).get("input_delta") or {})
        plan["cleanup_scope"] = {
            "capture_generation": str(self.generation),
            **_captured_counts(session, self.run_id, self.generation),
        }
        run.execution_options = {**(run.execution_options or {}), "input_delta": plan}
        session.add(run)
        session.flush()

    def prior_keys(
        self,
        session: Session,
        *,
        mapping_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        project_branch_id: uuid.UUID | None,
    ) -> Iterator[str]:
        contribution = EntityTabularContribution
        after = ""
        while True:
            page = list(
                session.scalars(
                    select(col(contribution.row_key))
                    .where(
                        col(contribution.mapping_id) == mapping_id,
                        col(contribution.tenant_id).is_not_distinct_from(tenant_id),
                        owned_by_clause(contribution, project_branch_id),
                        col(contribution.relationship_id).is_(None),
                        self.predicate(col(contribution.row_key)),
                        col(contribution.row_key) > after,
                    )
                    .distinct()
                    .order_by(col(contribution.row_key))
                    .limit(1000)
                )
            )
            if not page:
                return
            yield from page
            after = page[-1]
