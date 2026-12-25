"""Bounded row-version fences for independently verified source entity pages."""

import hashlib
import json

from sqlalchemy import text

from backend.core.ontology.branch_visibility import same_scope_sql


def source_entity_revision(session, *, mapping, table, rows, claim_ids, check_cancel):
    """Capture exact binding/claim membership and xmin while value read locks remain.

    Call again after phase commits and reject a changed digest. The worker must
    also prove global coverage, immutable input pins and its final lease fence;
    this attempt-local digest cannot establish a materialization baseline alone.
    """
    if not 0 < len(rows) <= 128 or len(claim_ids) > 10_000:
        raise ValueError("Source entity revisions require a bounded page")
    expected = {
        (str(row["contribution_id"]), str(row["entity_id"]), str(row["source_id"])) for row in rows
    }
    if len(expected) != len(rows) or len(set(map(str, claim_ids))) != len(claim_ids):
        raise ValueError("Source revision page repeats a binding or claim")
    params = dict(
        contributions=[row["contribution_id"] for row in rows],
        sources=[row["source_id"] for row in rows],
        mapping=mapping.id,
        table=table.id,
        project=mapping.project_id,
        tenant=mapping.tenant_id,
        branch=mapping.project_branch_id,
    )

    def scope(alias, name):
        tenant = (
            f"{alias}.tenant_id IS NULL"
            if mapping.tenant_id is None
            else f"{alias}.tenant_id=:tenant"
        )
        return f"{alias}.project_id=:project AND {tenant} AND " + same_scope_sql(
            f"{alias}.project_branch_id", ":branch", left_table=name
        )

    check_cancel()
    versions = session.execute(
        text(f"""
        SELECT c.id::text,e.id::text,s.id::text,c.xmin::text,e.xmin::text,s.xmin::text
        FROM entity_tabular_contributions c
        JOIN entities e ON e.id=c.entity_id
        JOIN entity_timeseries_source_refs s ON s.entity_id=e.id
        WHERE c.id=ANY(CAST(:contributions AS uuid[]))
          AND s.id=ANY(CAST(:sources AS uuid[]))
          AND c.mapping_id=:mapping AND s.mapping_id=:mapping
          AND c.datatable_id=:table AND s.datatable_id=:table
          AND {scope("c", "entity_tabular_contributions")}
          AND {scope("e", "entities")}
          AND {scope("s", "entity_timeseries_source_refs")}
        ORDER BY c.id,s.id LIMIT 129 FOR SHARE OF c,e,s
    """),
        params,
    ).all()
    if len(versions) != len(rows) or {tuple(row[:3]) for row in versions} != expected:
        raise ValueError("Source binding revision coverage changed")
    check_cancel()
    claims = session.execute(
        text(f"""
        SELECT i.id::text,i.xmin::text,({scope("i", "entity_identifier_claims")}) AS owned
        FROM entity_identifier_claims i
        WHERE i.entity_tabular_contribution_id=ANY(CAST(:contributions AS uuid[]))
          AND i.revoked_at IS NULL
        ORDER BY i.id LIMIT 10001 FOR SHARE OF i
    """),
        params,
    ).all()
    if (
        len(claims) != len(claim_ids)
        or {row[0] for row in claims} != set(map(str, claim_ids))
        or any(row[2] is not True for row in claims)
    ):
        raise ValueError("Source claim revision coverage changed")
    check_cancel()
    return hashlib.sha256(
        json.dumps(
            [list(map(tuple, versions)), list(map(tuple, claims))], separators=(",", ":")
        ).encode()
    ).hexdigest()
