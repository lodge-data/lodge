"""Preview or repair one bounded page of a completed mapping's missing lineage."""

from __future__ import annotations

import argparse
import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.edges import EmitterEnvelope
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.materialization.entity_lineage import (
    row_lineage_missing_sql,
    write_tabular_entity_lineage_from_contributions,
)

#: A contribution lacks its row edge, or its edge lacks the contribution's
#: snapshot pin; the same rule the materialization writer applies.
_MISSING_SQL = row_lineage_missing_sql("page", row_table="entity_tabular_contributions")


def repair_page(
    session: Session,
    *,
    run_id: uuid.UUID,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    after_row_key: str = "",
    after_id: uuid.UUID = uuid.UUID(int=0),
    batch_size: int = 1000,
    apply: bool = False,
) -> dict[str, Any]:
    """Check a keyset page; retain original evidence and leave valid edges untouched."""
    if not 1 <= batch_size <= 5000:
        raise ValueError("batch_size must be between 1 and 5000")
    scope = session.execute(
        text(
            "SELECT project_branch_id FROM tabular_ontology_materialization_runs "
            "WHERE id = :run_id AND tenant_id = :tenant_id AND project_id = :project_id"
        ),
        {"run_id": run_id, "tenant_id": tenant_id, "project_id": project_id},
    ).first()
    if scope is None:
        raise ValueError("run does not belong to the requested tenant and project")
    with project_branch_scope(scope[0]):
        run = session.get(TabularOntologyMaterializationRun, run_id)
    if run is None or run.tenant_id != tenant_id or run.project_id != project_id:
        raise ValueError("run does not belong to the requested tenant and project")
    if run.status != "completed" or run.completed_at is None:
        raise ValueError("repair requires a completed materialization")
    if apply:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"tabular-materialization:mapping:{run.mapping_id}"},
        )
    params = {
        "run_id": run.id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "branch_id": run.project_branch_id,
        "mapping_id": run.mapping_id,
        "datatable_id": run.datatable_id,
        "after_row_key": after_row_key,
        "after_id": after_id,
        "batch_size": batch_size,
    }
    latest = session.execute(
        text("""
        SELECT id FROM tabular_ontology_materialization_runs
        WHERE mapping_id = :mapping_id AND tenant_id = :tenant_id
          AND project_id = :project_id
          AND project_branch_id IS NOT DISTINCT FROM :branch_id
        ORDER BY created_at DESC, id DESC LIMIT 1
    """),
        params,
    ).scalar_one()
    if latest != run.id:
        raise ValueError("repair run was superseded; inspect the latest materialization")
    entity_type = session.execute(
        text("""
        SELECT mapping_config->>'entity_type' FROM tabular_ontology_mappings
        WHERE id = :mapping_id AND tenant_id = :tenant_id AND project_id = :project_id
          AND datatable_id = :datatable_id AND status = 'active'
          AND project_branch_id IS NOT DISTINCT FROM :branch_id
    """),
        params,
    ).scalar_one()
    rows = (
        session.execute(
            text(f"""
        WITH keys AS MATERIALIZED (
            SELECT id, row_key FROM entity_tabular_contributions
            WHERE tenant_id = :tenant_id AND mapping_id = :mapping_id
              AND project_id = :project_id
              AND project_branch_id IS NOT DISTINCT FROM :branch_id
              AND (row_key, id) > (:after_row_key, :after_id)
            ORDER BY row_key, id LIMIT :batch_size
        )
        SELECT keys.id, keys.row_key,
            page.datatable_id = :datatable_id
            AND page.relationship_id IS NULL AND page.entity_id IS NOT NULL
            AND page.error IS NULL
            AND EXISTS (
                SELECT 1 FROM entities e WHERE e.id = page.entity_id
                  AND e.project_id = :project_id AND e.tenant_id = :tenant_id
                  AND e.project_branch_id IS NOT DISTINCT FROM :branch_id
                  AND e.archived_at IS NULL
            ) AND {_MISSING_SQL} AS missing
        FROM keys JOIN LATERAL (
            SELECT * FROM entity_tabular_contributions c WHERE c.id = keys.id OFFSET 0
        ) page ON true ORDER BY keys.row_key, keys.id
    """),
            params,
        )
        .mappings()
        .all()
    )
    missing = [row["id"] for row in rows if row["missing"]]
    inserted = 0
    if apply and missing:
        inserted = write_tabular_entity_lineage_from_contributions(
            session,
            run=run,
            entity_type=entity_type,
            emitter=EmitterEnvelope(),
            contribution_ids=missing,
        )
        remaining = session.execute(
            text(f"""
            SELECT count(*) FROM entity_tabular_contributions page
            WHERE page.id = ANY(CAST(:ids AS uuid[])) AND {_MISSING_SQL}
        """),
            {"ids": missing},
        ).scalar_one()
        if remaining:
            raise ValueError("some missing lineage could not be repaired; page was not committed")
    return {
        "run_id": str(run_id),
        "apply": apply,
        "scanned": len(rows),
        "missing": len(missing),
        "inserted": inserted,
        "contribution_ids": [str(value) for value in missing],
        "next_cursor": (
            {"after_row_key": rows[-1]["row_key"], "after_id": str(rows[-1]["id"])}
            if rows
            else None
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run-id", "tenant-id", "project-id"):
        parser.add_argument(f"--{name}", type=uuid.UUID, required=True)
    parser.add_argument("--after-row-key", default="")
    parser.add_argument("--after-id", type=uuid.UUID, default=uuid.UUID(int=0))
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    engine = create_engine(settings.database_url.replace("+asyncpg", ""))
    with Session(engine) as session:
        session.execute(text("SET LOCAL statement_timeout = '30s'"))
        if not args.apply:
            session.execute(text("SET TRANSACTION READ ONLY"))
        result = repair_page(session, **vars(args))
        session.commit()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
