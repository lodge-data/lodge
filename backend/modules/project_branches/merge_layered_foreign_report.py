"""How many facts a branch wrote on existing Main rows, for review and the merge report.

A layered merge promotes them (``merge_layered_foreign``), so a reviewer should
see them before merging: "1,200 identifier claims on 1,200 existing Main
entities". The counts are informational; they never fail readiness.

Counting the facts probes each fact table's target index once per registered
target, which is seconds warm and tens of seconds cold for a registry of ~500K
targets, so the merge readiness counts them and the branch review API, which
must stay bounded, only names the tables (one statement of registry
primary-key probes).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.migrations.foreign_target_triggers import REGISTRY_TABLE, ForeignTargetColumn
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.merge_layered_foreign import policy, registered_columns

_NOUNS = {
    "entity_document_contributions": "document contributions",
    "entity_embeddings": "embeddings",
    "entity_geo_positions": "geo positions",
    "entity_identifier_claims": "identifier claims",
    "entity_profiles": "profiles",
    "entity_tabular_contributions": "tabular contributions",
    "entity_timeseries_observations": "time-series observations",
    "entity_timeseries_property_refs": "time-series property refs",
    "ontology_entity_contributions": "entity contributions",
    "ontology_object_states": "object states",
    "ontology_property_provenance": "property provenance rows",
    "ontology_property_values": "property values",
    "ontology_relationship_contributions": "relationship contributions",
    "tabular_relationship_assertions": "relationship assertions",
}
_TARGETS = {"entity": "entities", "relationship": "relationships"}


def foreign_fact_counts(session: Session, branch_id: uuid.UUID) -> list[dict[str, Any]]:
    """Per registry fact column with facts: targets holding one, facts and the merge policy."""

    entries: list[dict[str, Any]] = []
    for column in registered_columns(session, branch_id):
        # Registered targets whose branch facts are gone since do not count.
        targets, facts = session.execute(
            text(
                "SELECT count(*) FILTER (WHERE hit.facts > 0), coalesce(sum(hit.facts), 0) "
                f"FROM {REGISTRY_TABLE} registry CROSS JOIN LATERAL (SELECT count(*) AS facts "
                f"FROM {column.table} fact WHERE fact.{column.column} = registry.target_id "
                "AND fact.project_branch_id = :branch) hit "
                "WHERE registry.branch_id = :branch AND registry.table_name = :table "
                "AND registry.target_kind = :kind"
            ),
            {"branch": branch_id, "table": column.table, "kind": column.kind},
        ).one()
        if facts:
            entries.append(_entry(column, int(targets), int(facts)))
    return entries


def _entry(column: ForeignTargetColumn, targets: int | None, facts: int | None) -> dict[str, Any]:
    return {
        "table": column.table,
        "target_kind": column.kind,
        "targets": targets,
        "facts": facts,
        "policy": policy(column.table),
    }


def describe(entry: dict[str, Any]) -> str:
    noun = _NOUNS.get(entry["table"], entry["table"].replace("_", " "))
    targets = _TARGETS[entry["target_kind"]]
    if entry["facts"] is None:
        return f"{noun} on existing Main {targets}"
    return f"{entry['facts']:,} {noun} on {entry['targets']:,} existing Main {targets}"


def _informational(detail: str, entries: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "name": "foreign_facts",
        "status": "passed",
        "informational": True,
        "detail": detail,
        **extra,
        "tables": entries,
    }


def foreign_facts_check(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    """Readiness entry: the facts on existing Main rows this merge promotes."""

    entries = foreign_fact_counts(session, branch.id)
    detail = (
        "Promotes " + "; ".join(describe(entry) for entry in entries)
        if entries
        else "No facts on existing Main rows"
    )
    return _informational(detail, entries, count=sum(int(entry["facts"]) for entry in entries))


def foreign_facts_review(session: Session, branch_id: uuid.UUID) -> dict[str, Any] | None:
    """Review entry naming the tables with such facts, or None if there are none.

    The review stays bounded: one statement of registry primary-key probes,
    no counts; the merge's readiness report counts them.
    """

    entries = [_entry(column, None, None) for column in registered_columns(session, branch_id)]
    if not entries:
        return None
    detail = (
        "Merging promotes "
        + "; ".join(describe(entry) for entry in entries)
        + " (counted when the merge checks the branch)"
    )
    return _informational(detail, entries)


__all__ = ["describe", "foreign_fact_counts", "foreign_facts_check", "foreign_facts_review"]
