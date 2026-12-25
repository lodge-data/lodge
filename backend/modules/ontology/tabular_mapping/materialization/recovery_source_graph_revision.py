"""Fence all current relationship witnesses across recovery phase commits."""

import hashlib
import json
from uuid import UUID

from sqlalchemy import text

from backend.core.ontology.branch_visibility import same_scope_sql


def source_graph_revision(session, *, mapping, rows, resolved, check_cancel):
    """Hash locked scoped row identities/versions after provenance and value checks.

    This is attempt-local evidence, not a baseline. Source-pair coverage, target
    absence, immutable input pins and the lease fence are separate prerequisites.
    """
    if not 0 < len(rows) <= 2000 or not 0 < len(resolved) <= 16:
        raise ValueError("Source graph revision requires bounded witness pages")
    edges = {UUID(row["id"]) for row in rows}
    evidence = {UUID(row["evidence_id"]) for row in rows}
    if len(edges) != len(rows) or len(evidence) != len(rows):
        raise ValueError("Source graph revision repeats an output witness")
    contributions = {UUID(str(row[side]["id"])) for row in rows for side in ("source", "target")}
    entities = {UUID(str(row[side]["entity_id"])) for row in rows for side in ("source", "target")}
    owners = {mapping.id, *(item.target_mapping.id for item in resolved)}
    groups = (
        ("entity_relationships", edges),
        ("ontology_relationship_contributions", evidence),
        ("entity_tabular_contributions", contributions),
        ("entities", entities),
        ("tabular_ontology_mappings", owners),
    )
    digest = hashlib.sha256()
    for table, ids in groups:
        check_cancel()
        tenant = "r.tenant_id IS NULL" if mapping.tenant_id is None else "r.tenant_id=:tenant"
        scope = same_scope_sql("r.project_branch_id", ":branch", left_table=table)
        versions = session.execute(
            text(f"""
            SELECT r.id::text,r.xmin::text FROM {table} r
            WHERE r.id=ANY(CAST(:ids AS uuid[])) AND r.project_id=:project
              AND {tenant} AND {scope}
            ORDER BY r.id FOR SHARE OF r
        """),
            dict(
                ids=list(ids),
                project=mapping.project_id,
                tenant=mapping.tenant_id,
                branch=mapping.project_branch_id,
            ),
        ).all()
        if len(versions) != len(ids) or {row[0] for row in versions} != set(map(str, ids)):
            raise ValueError("Source graph witness revision coverage changed")
        digest.update(
            json.dumps([table, list(map(tuple, versions))], separators=(",", ":")).encode()
        )
    check_cancel()
    return digest.hexdigest()
