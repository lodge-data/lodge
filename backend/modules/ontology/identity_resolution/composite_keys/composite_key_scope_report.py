"""What each composite key can and cannot match across sources, for the run report.

A source-scoped key pairs entities only within one source table. That is right
for row identifiers that collide between tables and wrong for a business key
every table shares, and nothing about a run's counts tells the two apart: a key
that could never link the people in five tables reports zero candidates exactly
like a key that found no duplicates. This report states each key's reach and
warns when the entity type spans sources a key cannot cross.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_scope import (
    entity_where_sql,
)
from backend.modules.ontology.identity_resolution.types import (
    COMPOSITE_KEY_SCOPE_PROJECT,
    composite_key_matches_across_sources,
    source_confining_component_kinds,
)

_CROSS_SOURCE_REMEDY = (
    "To link the same entity across sources, declare a composite key with scope "
    "'project' whose components are identifiers or properties every source carries "
    "(update_entity_resolution_contract composite_key_config, or scope 'project' in "
    "each mapping's identity_resolution.composite_keys)."
)


def composite_key_scope_report(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    specs: list[dict[str, Any]],
) -> dict[str, Any]:
    keys = [_key_reach(spec) for spec in specs]
    per_source = [key["name"] for key in keys if not key["matches_across_sources"]]
    cross_source = [key["name"] for key in keys if key["matches_across_sources"]]
    warnings = [
        f"composite key {key['name']!r} has scope 'project' but its "
        f"{', '.join(key['source_confining_components'])} component differs per "
        "source, so it matches only within one source."
        for key in keys
        if key["scope"] == COMPOSITE_KEY_SCOPE_PROJECT and not key["matches_across_sources"]
    ]
    report: dict[str, Any] = {
        "keys": keys,
        "per_source_keys": per_source,
        "cross_source_keys": cross_source,
        "warnings": warnings,
    }
    if not per_source:
        # Every key crosses sources, so how the entities spread over sources can
        # limit nothing; the count would be a scan of the type for no warning.
        return report
    sources = _entity_source_counts(session, run=run, contract=contract)
    entities_without_source = sources.pop(None, 0)
    report["entity_sources"] = len(sources)
    report["entities_without_source_asset"] = entities_without_source
    if len(sources) > 1:
        warning = (
            f"{len(per_source)} of {len(keys)} composite keys match only within one "
            f"source ({', '.join(per_source)}), and this entity type has entities in "
            f"{len(sources)} sources, so these keys never link entities from different "
            "sources."
        )
        if not cross_source:
            warning += " No composite key on this contract matches across sources."
        warnings.append(f"{warning} {_CROSS_SOURCE_REMEDY}")
    if entities_without_source:
        warnings.append(
            f"{entities_without_source} entities have no source asset, so the keys that "
            f"match only within one source ({', '.join(per_source)}) never match them."
        )
    return report


def composite_key_scope_warnings(metadata_json: Mapping[str, Any] | None) -> list[str]:
    """The scope warnings a run recorded, for run reads to lift to the top level."""

    node: Any = metadata_json or {}
    for key in ("candidate_summary", "composite_key", "scope"):
        node = node.get(key) if isinstance(node, Mapping) else None
    if not isinstance(node, Mapping):
        return []
    return [str(item) for item in node.get("warnings") or []]


def _key_reach(spec: dict[str, Any]) -> dict[str, Any]:
    raw_source = spec.get("source")
    source: dict[str, Any] = raw_source if isinstance(raw_source, dict) else {}
    reach: dict[str, Any] = {
        "name": str(spec["name"]),
        "scope": str(spec.get("scope") or ""),
        "matches_across_sources": composite_key_matches_across_sources(spec),
        "source_confining_components": source_confining_component_kinds(spec),
    }
    if source.get("kind") == "tabular_mapping":
        reach["source_datatable_id"] = source.get("datatable_id")
        reach["source_mapping_id"] = source.get("mapping_id")
    return reach


def _entity_source_counts(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
) -> dict[uuid.UUID | None, int]:
    params: dict[str, Any] = {
        "tenant_id": run.tenant_id,
        "project_id": run.project_id,
        "entity_type_name": contract.entity_type_name,
    }
    # An empty spec carries no source predicates: every entity of the type counts.
    where_sql = entity_where_sql({}, params)
    rows = session.execute(
        text(
            f"""
            SELECT e.source_asset_id AS source_asset_id, count(*)::bigint AS entity_count
            FROM entities e
            WHERE {where_sql}
            GROUP BY e.source_asset_id
            """  # nosec B608 - predicates are fixed SQL with bound parameters
        ),
        params,
    ).all()
    return {row.source_asset_id: int(row.entity_count) for row in rows}
