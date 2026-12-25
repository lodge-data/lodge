"""Compact persistence contract for row-backed tabular relationship evidence."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal, cast

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owner_of, owner_of_label
from backend.core.project_branches.contract_tables import MAIN_NAMESPACE_ID
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.asset_locators.datatable_builders import datatable_cell_locator
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)

ASSERTION_NAMESPACE = uuid.UUID("a23095a3-156f-5d83-9b21-e03d427d823e")
LEDGER_MODE_ENV = "LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE"
_LEDGER_MODES = frozenset({"legacy", "dual", "compact", "bundled"})


def tabular_relationship_ledger_mode() -> Literal["legacy", "dual", "compact", "bundled"]:
    """Return the rollout mode; legacy keeps the additive reader release dormant."""

    value = os.environ.get(LEDGER_MODE_ENV, "legacy").strip().lower()
    if value not in _LEDGER_MODES:
        raise ValueError(
            f"{LEDGER_MODE_ENV} must be legacy, dual, compact, or bundled; got {value!r}"
        )
    return cast(Literal["legacy", "dual", "compact", "bundled"], value)


def branch_scope_id(project_branch_id: uuid.UUID | None) -> uuid.UUID:
    return project_branch_id or MAIN_NAMESPACE_ID


def tabular_assertion_id(contribution_key: str) -> uuid.UUID:
    normalized = str(contribution_key or "").strip()
    if not normalized:
        raise ValueError("tabular relationship assertion key must be nonempty")
    return uuid.uuid5(ASSERTION_NAMESPACE, normalized)


def tabular_mapping_id_for_relationship_scope(
    projector_id: str,
    write_scope: str,
) -> uuid.UUID | None:
    prefix = f"{TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY}:"
    if not projector_id.startswith(prefix) or write_scope != projector_id:
        return None
    try:
        return uuid.UUID(projector_id.removeprefix(prefix))
    except ValueError:
        return None


def tabular_relationship_assertion_value(
    *,
    project_branch_id: uuid.UUID | None,
    contribution_key: str,
    evidence_id: uuid.UUID | None,
    entity_tabular_contribution_id: uuid.UUID,
    relationship_id: uuid.UUID,
    source_columns: Iterable[str],
    join_table_id: uuid.UUID | None,
) -> dict[str, Any]:
    assertion_id = tabular_assertion_id(contribution_key)
    return {
        "branch_scope_id": branch_scope_id(project_branch_id),
        "project_branch_id": project_branch_id,
        "assertion_id": assertion_id,
        "evidence_id": evidence_id or assertion_id,
        "contribution_key": contribution_key,
        "entity_tabular_contribution_id": entity_tabular_contribution_id,
        "relationship_id": relationship_id,
        "join_table_id": join_table_id,
        "source_columns": [str(column) for column in source_columns],
    }


def persist_tabular_relationship_assertion_values(
    session: Session,
    values: Sequence[Mapping[str, Any]],
) -> int:
    """Set-wise upsert assertions so retries converge on the newest row evidence."""

    if not values:
        return 0
    if session.get_bind().dialect.name != "postgresql":
        statement = pg_insert(TabularRelationshipAssertion).values(list(values))
        session.execute(
            statement.on_conflict_do_update(
                index_elements=["branch_scope_id", "assertion_id"],
                set_={
                    "entity_tabular_contribution_id": (
                        statement.excluded.entity_tabular_contribution_id
                    ),
                    "relationship_id": statement.excluded.relationship_id,
                    "source_columns": statement.excluded.source_columns,
                },
            )
        )
        return len(values)

    payload = json.dumps(list(values), default=str, separators=(",", ":"))
    session.execute(
        text(
            """
            WITH staged AS MATERIALIZED (
                SELECT * FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS row(
                    branch_scope_id uuid,
                    project_branch_id uuid,
                    assertion_id uuid,
                    evidence_id uuid,
                    contribution_key text,
                    entity_tabular_contribution_id uuid,
                    relationship_id uuid,
                    join_table_id uuid,
                    source_columns jsonb
                )
            )
            INSERT INTO tabular_relationship_assertions (
                branch_scope_id,
                project_branch_id,
                assertion_id,
                evidence_id,
                contribution_key,
                entity_tabular_contribution_id,
                relationship_id,
                join_table_id,
                source_columns
            )
            SELECT DISTINCT ON (branch_scope_id, assertion_id)
                branch_scope_id,
                project_branch_id,
                assertion_id,
                evidence_id,
                contribution_key,
                entity_tabular_contribution_id,
                relationship_id,
                join_table_id,
                source_columns
            FROM staged
            ORDER BY branch_scope_id, assertion_id
            ON CONFLICT (branch_scope_id, assertion_id) DO UPDATE SET
                project_branch_id = EXCLUDED.project_branch_id,
                evidence_id = EXCLUDED.evidence_id,
                contribution_key = EXCLUDED.contribution_key,
                entity_tabular_contribution_id = EXCLUDED.entity_tabular_contribution_id,
                relationship_id = EXCLUDED.relationship_id,
                join_table_id = EXCLUDED.join_table_id,
                source_columns = EXCLUDED.source_columns
            """
        ),
        {"payload": payload},
    )
    return len(values)


def compact_evidence_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    relationship_ids: Iterable[uuid.UUID],
) -> list[OntologyRelationshipContribution]:
    """Reconstruct the generic evidence contract from compact assertions."""

    ids = tuple(relationship_ids)
    if not ids:
        return []
    stmt = (
        select(
            TabularRelationshipAssertion,
            EntityTabularContribution,
            EntityRelationship,
        )
        .join(
            EntityTabularContribution,
            col(EntityTabularContribution.id)
            == TabularRelationshipAssertion.entity_tabular_contribution_id,
        )
        .join(
            EntityRelationship,
            col(EntityRelationship.id) == TabularRelationshipAssertion.relationship_id,
        )
        .where(col(EntityTabularContribution.project_id) == project_id)
        .where(col(TabularRelationshipAssertion.relationship_id).in_(ids))
        .order_by(col(EntityTabularContribution.created_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityTabularContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTabularContribution.tenant_id) == tenant_id)
    rows: list[OntologyRelationshipContribution] = []
    for assertion, contribution, relationship in session.execute(stmt):
        project_branch_id = assertion.project_branch_id
        # The write helper is the only producer. Detect corruption instead of
        # allowing a forged scope discriminator to cross a branch boundary.
        # Compare owners: a merged branch's rows are Main's under either label,
        # and compaction relabels the two tables at different times.
        if owner_of(contribution, session) != owner_of_label(
            project_branch_id, table="tabular_relationship_assertions", session=session
        ):
            raise RuntimeError("tabular relationship assertion branch scope mismatch")
        rows.append(
            OntologyRelationshipContribution.model_construct(
                id=assertion.evidence_id,
                created_at=contribution.created_at,
                updated_at=contribution.updated_at,
                tenant_id=contribution.tenant_id,
                project_id=contribution.project_id,
                project_branch_id=project_branch_id,
                source_asset_kind=contribution.source_asset_kind,
                source_asset_id=contribution.source_asset_id,
                source_locator=contribution.source_locator,
                source_materialization_id=contribution.source_materialization_id,
                contribution_key=assertion.contribution_key,
                relationship_type=relationship.relationship_type,
                relationship_properties={
                    "_tabular": {
                        "mapping_id": str(contribution.mapping_id),
                        "datatable_id": str(contribution.datatable_id),
                        "row_key": contribution.row_key,
                        "relationship_key": assertion.contribution_key,
                        "projector_key": TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
                        **(
                            {"join_table_id": str(assertion.join_table_id)}
                            if assertion.join_table_id is not None
                            else {}
                        ),
                    }
                },
                evidence_locator=datatable_cell_locator(
                    row_key=contribution.row_key,
                    identity=contribution.identity_values,
                    columns=assertion.source_columns,
                    transaction_id=contribution.source_transaction_id,
                    role="evidence_locator",
                ),
                evidence_summary=None,
                from_entity_id=relationship.from_entity_id,
                to_entity_id=relationship.to_entity_id,
                relationship_id=assertion.relationship_id,
                status="active",
                projection_run_id=contribution.projection_run_id,
                output_locator=None,
                projector_id=tabular_relationship_projector_id(contribution.mapping_id),
                write_scope=tabular_relationship_write_scope(contribution.mapping_id),
                confidence=contribution.confidence,
                review_status=contribution.review_status,
                polarity="asserted",
            )
        )
    return rows


__all__ = [
    "ASSERTION_NAMESPACE",
    "LEDGER_MODE_ENV",
    "branch_scope_id",
    "compact_evidence_rows",
    "persist_tabular_relationship_assertion_values",
    "tabular_assertion_id",
    "tabular_mapping_id_for_relationship_scope",
    "tabular_relationship_assertion_value",
    "tabular_relationship_ledger_mode",
]
