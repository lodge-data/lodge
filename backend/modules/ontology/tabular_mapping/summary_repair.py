"""Plan numeric profile summaries against unchanged, published observations."""

from copy import deepcopy

from sqlalchemy import text

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import (
    fingerprint,
    require_repair_baseline,
    scoped_params,
)

FUNCTIONS = frozenset({"mean", "sum", "min", "max", "count", "first", "latest"})


def summary_scope_sql():
    """Source owners and resolved profiles; never count the same source twice."""
    return f"""WITH RECURSIVE {effective_revision_membership_cte(inline=True)},
    sources AS MATERIALIZED (
        SELECT s.id, s.entity_id FROM entity_timeseries_source_refs s
        WHERE s.mapping_id = :mapping AND s.project_id = :project
          AND s.tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid)
          AND {
        same_scope_sql(
            "s.project_branch_id",
            "CAST(:branch AS uuid)",
            left_table="entity_timeseries_source_refs",
        )
    }
    ), owners AS NOT MATERIALIZED (
        SELECT entity_id AS entity_id, id AS source_id FROM sources
        UNION
        SELECT m.canonical_entity_id, s.id FROM sources s
        JOIN effective_revision_memberships m ON m.member_entity_id = s.entity_id
    )"""


def summary_params(mapping, plan):
    return {**scoped_params(mapping), "active_revision_id": plan["revision_id"]}


def preview_summaries(session, *, mapping, table, summaries):
    parent = require_repair_baseline(session, mapping=mapping, table=table)
    if mapping.mapping_config.get("aggregation") != "time_series":
        raise ValueError("Profile summaries require a time-series mapping.")
    specs = {p["property"]: p for p in mapping.mapping_config.get("time_series_properties", [])}
    if not summaries or any(
        name not in specs or specs[name]["value_type"] != "number" or fn not in FUNCTIONS
        for name, fn in summaries.items()
    ):
        raise ValueError("Choose summary functions for numeric time-series properties.")
    changes = {k: v for k, v in summaries.items() if v != specs[k].get("shadow", "latest")}
    if not changes:
        raise ValueError("Choose at least one different summary function.")
    after = deepcopy(mapping.mapping_config)
    for spec in after["time_series_properties"]:
        if spec["property"] in changes:
            spec["shadow"] = changes[spec["property"]]
    revision = active_entity_graph_revision_id(session, project_id=mapping.project_id)
    plan = {
        "kind": "summaries",
        "before_config": mapping.mapping_config,
        "after_config": after,
        "mapping_updated_at": mapping.updated_at.isoformat(),
        "parent_id": str(parent.id),
        "source_transaction_id": str(table.live_transaction_id),
        "revision_id": str(revision) if revision else None,
        "summaries": changes,
        "ordinals": [],
        "relationships": 0,
    }
    session.execute(text("SET LOCAL statement_timeout = '5s'"))
    coverage = (
        session.execute(
            text(f"""SELECT source_count, definition_count,
        definition_fingerprint, updated_at FROM entity_timeseries_source_ref_coverage
        WHERE mapping_id = :mapping AND project_id = :project
          AND tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid)
          AND {
                same_scope_sql(
                    "project_branch_id",
                    "CAST(:branch AS uuid)",
                    left_table="entity_timeseries_source_ref_coverage",
                )
            }"""),
            scoped_params(mapping),
        )
        .mappings()
        .one_or_none()
    )
    if coverage is None:
        raise ValueError("Publish time-series source references before repairing summaries.")
    plan["coverage"] = dict(coverage)
    plan["coverage"]["updated_at"] = str(coverage["updated_at"])
    counts = (
        session.execute(
            text(
                summary_scope_sql()
                + """
        SELECT count(DISTINCT entity_id) AS entities,
          (SELECT count(*) FROM sources) AS sources FROM owners"""
            ),
            summary_params(mapping, plan),
        )
        .mappings()
        .one()
    )
    if counts["sources"] != coverage["source_count"]:
        raise ValueError("Source coverage changed; repair fast reads before updating summaries.")
    plan["bundles"] = counts["entities"]
    return plan, fingerprint(plan)
