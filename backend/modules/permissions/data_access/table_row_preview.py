"""Read-only impact counts for real raw rows, without exposing their values."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.row_provenance import RowProvenance
from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.storage.archive_stream import open_archive_arrow_stream
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.authority import needs_of, require
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.impact import LookupResolver
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.table_row_authority import RowRuleAuthority
from backend.modules.permissions.data_access.table_row_rules import evaluate_table_row_rule
from backend.modules.permissions.data_access.table_row_targets import row_rule_tables
from backend.workers.access_context import require_system_access


def preview_table_row_rule(
    session: Session,
    project_id: uuid.UUID,
    rule: ClassificationRule,
    rule_id: uuid.UUID | None,
    progress: Progress,
    *,
    actor_id: uuid.UUID | None,
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.table_row_access import (
        TableRowsChanged,
        _source_state,
    )

    require_system_access()
    if rule.target != "table_rows" or rule.table_id is None or progress.fence is None:
        raise PermissionError("Raw row preview requires an exact table and worker lease")
    authority = RowRuleAuthority(session, project_id, actor_id)
    require(session, project_id, authority.actor, needs_of(session, project_id, rule))
    resolver = LookupResolver(session, project_id)
    owner = f"rule:{rule_id}" if rule_id else None
    totals = dict(scanned=0, matching=0, added=0, removed=0, changed=0)
    snapshots = {}
    known: dict[str, Any] = {}
    checked: set[str] = set()
    for table_id, branch in row_rule_tables(session, project_id, rule.table_id):
        with selected_branch_scope(branch):
            table = session.get(DataTable, table_id)
            if table is None or table.project_id != project_id:
                raise TableRowsChanged("Table disappeared during its raw row impact preview")
            snapshots[table_id] = _source_state(session, table_id)
            secret = session.scalar(
                text("SELECT secret FROM lodge_private.table_row_signing_keys WHERE project_id=:p"),
                {"p": project_id},
            )
            logical = session.scalar(
                text(
                    "SELECT coalesce((SELECT logical_asset_id "
                    "FROM lodge_private.asset_access_instances WHERE project_id=:p "
                    "AND asset_kind='datatable' AND asset_id=:t),CAST(:t AS uuid))"
                ),
                {"p": project_id, "t": table_id},
            )
            signer = RowProvenance(project_id, logical, bytes(secret) if secret else b"\0" * 32)
            source = (
                open_archive_arrow_stream(table, governor=ReadGovernor.system())
                if table.live_transaction_id is None and table.archived_parquet_key
                else open_datatable_arrow_stream(session, table, governor=ReadGovernor.system())
            )
            with source as stream:
                for batch in stream.iter_batches(max_batch_rows=4096):
                    if not progress.fence():
                        return {"cancelled": True, **totals}
                    rows = batch.to_pylist()
                    sources = [signer.sources(row) for row in rows]
                    tuple_ids = {
                        identifier
                        for parts in sources
                        for values in parts.values()
                        for identifier in values.values()
                    }
                    authority.check([], tuple_ids - checked)
                    checked.update(tuple_ids)
                    missing = tuple_ids - known.keys()
                    if missing:
                        for identifier, scopes, markings in session.execute(
                            text(
                                "SELECT id,scope_requirements,markings FROM access_tuples "
                                "WHERE project_id=:p AND id=ANY(:ids)"
                            ),
                            {"p": project_id, "ids": [uuid.UUID(value) for value in missing]},
                        ):
                            known[str(identifier)] = {
                                "scopes": scopes,
                                "markings": sorted(str(value) for value in markings),
                            }
                    raw = [
                        {k: v for k, v in row.items() if not is_internal_column(k)} for row in rows
                    ]
                    evaluated = evaluate_table_row_rule(rule, raw, resolver)
                    for parts, requirement in zip(sources, evaluated, strict=True):
                        before = (
                            {
                                operation: known[values[owner]]
                                for operation, values in parts.items()
                                if owner in values
                            }
                            if owner
                            else {}
                        )
                        after = (
                            {}
                            if requirement.is_open
                            else {
                                operation: requirement.canonical() for operation in rule.operations
                            }
                        )
                        totals["scanned"] += 1
                        totals["matching"] += bool(after)
                        totals["added"] += bool(after) and not before
                        totals["removed"] += bool(before) and not after
                        totals["changed"] += bool(before and after) and (
                            json.dumps(before, sort_keys=True) != json.dumps(after, sort_keys=True)
                        )
                    if not progress.step(totals["scanned"]):
                        return {"cancelled": True, **totals}
    for table_id, state in snapshots.items():
        if _source_state(session, table_id) != state:
            raise TableRowsChanged("Table changed during its raw row impact preview")
    authority.fence()
    if not progress.fence():
        return {"cancelled": True, **totals}
    return {
        "kind": "classification",
        "target": "table_rows",
        **totals,
        "unseen_values": len(resolver.unseen),
    }
