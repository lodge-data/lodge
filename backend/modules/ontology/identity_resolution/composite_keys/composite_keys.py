"""Set-based composite source-key candidate generation."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_retention import (
    candidate_persistence_label,
    should_persist_decision_candidate,
)
from backend.modules.ontology.identity_resolution.candidates.candidates import (
    _claims_by_entity,
    _hard_identifier_conflicts,
    _new_candidate,
    _pair_already_claimed,
)
from backend.modules.ontology.identity_resolution.common import (
    _choose_keeper,
    _entities_by_id,
    persist_candidates_tolerating_retirement,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_groups import (
    composite_key_groups,
    disclosable_values,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_scope import (
    entity_where_sql,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_scope_report import (
    composite_key_scope_report,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_sql import (
    component_expression,
    entity_payload_hash_expression,
    same_source_divergence_expression,
)
from backend.modules.ontology.identity_resolution.types import (
    CandidateBuildResult,
    composite_key_matches_across_sources,
    entity_unique_composite_key_specs,
    entity_unique_identifier_namespaces,
    pair_key,
    source_asset_conflict_identifier_namespaces,
)

from .composite_key_disambiguators import disambiguating_property_stats


def _composite_key_candidates_from_db(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    pair_actions: dict[str, str],
    persist_candidates: bool = True,
) -> CandidateBuildResult:
    specs = entity_unique_composite_key_specs(contract)
    if not specs:
        return CandidateBuildResult(candidates=[], stats={"skipped": "no_composite_keys"})

    candidates: list[EntityResolutionCandidate] = []
    persisted_candidates: list[EntityResolutionCandidate] = []
    action_counts: Counter[str] = Counter()
    stats_by_key: dict[str, Any] = {}
    hard_namespaces = entity_unique_identifier_namespaces(contract)
    source_asset_namespaces = source_asset_conflict_identifier_namespaces(contract)
    scope_report = composite_key_scope_report(session, run=run, contract=contract, specs=specs)
    reach_by_key = {
        key["name"]: {
            "scope": key["scope"],
            "matches_across_sources": key["matches_across_sources"],
        }
        for key in scope_report["keys"]
    }
    for spec in specs:
        key_name = str(spec["name"])
        if (
            not persist_candidates
            and len(specs) == 1
            and not hard_namespaces
            and not source_asset_namespaces
            and not pair_actions
        ):
            stats_by_key[key_name] = _composite_key_group_summary(
                session,
                run=run,
                contract=contract,
                spec=spec,
            )
            stats_by_key[key_name].update(reach_by_key[key_name])
            auto_merge_count = int(stats_by_key[key_name]["candidate_pairs"] or 0)
            return CandidateBuildResult(
                candidates=[],
                stats={
                    "source": "sql_composite_source_keys",
                    "composite_keys": stats_by_key,
                    "scope": scope_report,
                    "candidate_pairs": auto_merge_count,
                    "auto_merge": auto_merge_count,
                    "cannot_link": 0,
                    "auto_merge_hard_identifier_conflicts": 0,
                    "blocked_hard_identifier_conflicts": 0,
                    "candidate_persistence": "preflight_only",
                    "preflight_mode": "aggregate_without_entity_load",
                },
            )
        groups = composite_key_groups(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            entity_type_name=contract.entity_type_name,
            spec=spec,
        )
        stats_by_key[key_name] = {
            **reach_by_key[key_name],
            "component_count": len(spec.get("components") or []),
            "duplicate_blocks": len(groups),
            "largest_duplicate_block": max(
                (len(set(group.entity_ids)) for group in groups),
                default=0,
            ),
            "candidate_pairs": sum(max(0, len(set(group.entity_ids)) - 1) for group in groups),
            "divergent_payload_blocks": sum(1 for group in groups if group.payload_variants > 1),
            "non_unique_blocks": sum(
                1
                for group in groups
                if (
                    group.same_source_divergence
                    if _sources_may_differ(contract, spec)
                    else group.payload_variants > 1
                )
            ),
            "largest_payload_variants": max(
                (group.payload_variants for group in groups),
                default=0,
            ),
            "largest_divergent_duplicate_block": max(
                (len(set(group.entity_ids)) for group in groups if group.payload_variants > 1),
                default=0,
            ),
            "largest_exact_duplicate_block": max(
                (len(set(group.entity_ids)) for group in groups if group.payload_variants <= 1),
                default=0,
            ),
        }
        if stats_by_key[key_name]["non_unique_blocks"]:
            stats_by_key[key_name]["disambiguating_properties"] = (
                _disambiguating_property_stats_for_spec(
                    session,
                    run=run,
                    contract=contract,
                    spec=spec,
                )
            )
        if not groups:
            continue
        entity_ids = {entity_id for group in groups for entity_id in group.entity_ids}
        entity_lookup = _entities_by_id(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            entity_type_name=contract.entity_type_name,
            entity_ids=entity_ids,
        )
        claims_by_entity = _claims_by_entity(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            entity_ids=set(entity_lookup),
        )
        for group in groups:
            distinct_ids = sorted(
                {entity_id for entity_id in group.entity_ids if entity_id in entity_lookup},
                key=str,
            )
            if len(distinct_ids) < 2:
                continue
            keeper_id = _choose_keeper(entity_lookup, distinct_ids, contract=contract)
            for duplicate_id in distinct_ids:
                if duplicate_id == keeper_id:
                    continue
                key = pair_key(keeper_id, duplicate_id)
                conflicts = _hard_identifier_conflicts(
                    keeper_id,
                    duplicate_id,
                    hard_namespaces=hard_namespaces,
                    source_asset_namespaces=source_asset_namespaces,
                    claims_by_entity=claims_by_entity,
                )
                if conflicts:
                    action = RESOLUTION_CANDIDATE_CANNOT_LINK
                    source_kind = "composite_key_conflict"
                    explanation = (
                        "Composite source key matched, but entity-unique identifiers conflict."
                    )
                else:
                    action = RESOLUTION_CANDIDATE_AUTO_MERGE
                    source_kind = "composite_key"
                    explanation = f"Matching source-defined composite key {key_name}."
                if _pair_already_claimed(pair_actions, key, action):
                    continue
                action_counts[action] += 1
                pair_actions[key] = action
                candidate = _new_candidate(
                    run=run,
                    contract=contract,
                    pair=key,
                    source_entity_id=keeper_id,
                    candidate_entity_id=duplicate_id,
                    source_kind=source_kind,
                    score=1.0,
                    action=action,
                    explanation=explanation,
                    evidence={
                        "composite_key": key_name,
                        "components": list(spec.get("components") or []),
                        "values": disclosable_values(spec, group),
                        "payload_variants": group.payload_variants,
                        "conflicts": conflicts,
                    },
                )
                candidates.append(candidate)
                if persist_candidates and should_persist_decision_candidate(contract, action):
                    persisted_candidates.append(candidate)

    persisted_candidates, _dropped_retired = persist_candidates_tolerating_retirement(
        session, candidates=persisted_candidates, run_id=run.id
    )
    return CandidateBuildResult(
        candidates=candidates,
        stats={
            "source": "sql_composite_source_keys",
            "composite_keys": stats_by_key,
            "scope": scope_report,
            "candidate_pairs": sum(action_counts.values()),
            "auto_merge": action_counts.get(RESOLUTION_CANDIDATE_AUTO_MERGE, 0),
            "cannot_link": action_counts.get(RESOLUTION_CANDIDATE_CANNOT_LINK, 0),
            "stored_candidates": len(persisted_candidates),
            "auto_merge_hard_identifier_conflicts": 0,
            "blocked_hard_identifier_conflicts": action_counts.get(
                RESOLUTION_CANDIDATE_CANNOT_LINK,
                0,
            ),
            "candidate_persistence": candidate_persistence_label(
                persist_candidates=persist_candidates,
                stored_count=len(persisted_candidates),
                generated_count=len(candidates),
            ),
        },
    )


def _sources_may_differ(contract: EntityResolutionContract, spec: dict[str, Any]) -> bool:
    """Whether rows of different sources that share the key are expected to differ.

    ``non_unique_blocks`` counts the blocks that show a key does not identify
    one thing. Rows of one source that differ always do. Rows of different
    sources carry different columns, so under a key meant to cross sources
    their differences show nothing. A wildcard contract compares different
    entity types, where they still might.
    """

    return contract.entity_type_name != "*" and composite_key_matches_across_sources(spec)


def _composite_key_group_summary(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    spec: dict[str, Any],
) -> dict[str, Any]:
    components = list(spec.get("components") or [])
    if not components:
        return _empty_group_summary(component_count=0)
    params: dict[str, Any] = {
        "tenant_id": run.tenant_id,
        "project_id": run.project_id,
        "entity_type_name": contract.entity_type_name,
    }
    joins: list[str] = []
    selects: list[str] = []
    component_columns: list[str] = []
    for index, component in enumerate(components):
        column_name = f"component_{index}"
        component_columns.append(column_name)
        selects.append(
            f"{component_expression(session, component, index=index, joins=joins, params=params)} "
            f"AS {column_name}"
        )
    where_sql = entity_where_sql(spec, params)
    not_null_predicate = " AND ".join(f"{column} IS NOT NULL" for column in component_columns)
    group_by = ", ".join(component_columns)
    # Component SQL fragments are generated from normalized contract specs and bind params.
    sql = (  # nosec B608
        f"""
        WITH raw_components AS (
            SELECT
                e.id AS entity_id,
                e.properties,
                e.source_asset_id,
                {", ".join(selects)}
            FROM entities e
            {" ".join(joins)}
            WHERE {where_sql}
        ),
        entity_components AS (
            SELECT *
            FROM raw_components
            WHERE {not_null_predicate}
        ),
        keyed AS (
            SELECT
                {group_by},
                count(DISTINCT entity_id)::bigint AS entity_count,
                count(DISTINCT {entity_payload_hash_expression()})::bigint AS payload_variants,
                {same_source_divergence_expression()} AS same_source_divergence
            FROM entity_components
            GROUP BY {group_by}
        ),
        duplicate_blocks AS (
            SELECT entity_count, payload_variants, same_source_divergence
            FROM keyed
            WHERE entity_count > 1
        )
        SELECT
            count(*)::bigint AS duplicate_blocks,
            coalesce(max(entity_count), 0)::bigint AS largest_duplicate_block,
            coalesce(sum(entity_count - 1), 0)::bigint AS candidate_pairs,
            coalesce(
                sum(CASE WHEN payload_variants > 1 THEN 1 ELSE 0 END),
                0
            )::bigint AS divergent_payload_blocks,
            count(*) FILTER (WHERE same_source_divergence)::bigint
                AS same_source_divergent_blocks,
            coalesce(max(payload_variants), 0)::bigint AS largest_payload_variants,
            coalesce(
                max(CASE WHEN payload_variants > 1 THEN entity_count ELSE 0 END),
                0
            )::bigint AS largest_divergent_duplicate_block,
            coalesce(
                max(CASE WHEN payload_variants <= 1 THEN entity_count ELSE 0 END),
                0
            )::bigint AS largest_exact_duplicate_block
        FROM duplicate_blocks
    """
    )
    row = session.execute(text(sql), params).one()
    summary: dict[str, Any] = {
        "component_count": len(components),
        "duplicate_blocks": int(row.duplicate_blocks or 0),
        "largest_duplicate_block": int(row.largest_duplicate_block or 0),
        "candidate_pairs": int(row.candidate_pairs or 0),
        "divergent_payload_blocks": int(row.divergent_payload_blocks or 0),
        "non_unique_blocks": int(
            (
                row.same_source_divergent_blocks
                if _sources_may_differ(contract, spec)
                else row.divergent_payload_blocks
            )
            or 0
        ),
        "largest_payload_variants": int(row.largest_payload_variants or 0),
        "largest_divergent_duplicate_block": int(row.largest_divergent_duplicate_block or 0),
        "largest_exact_duplicate_block": int(row.largest_exact_duplicate_block or 0),
    }
    if summary["non_unique_blocks"]:
        summary["disambiguating_properties"] = disambiguating_property_stats(
            session,
            params=params,
            selects=selects,
            joins=joins,
            component_columns=component_columns,
            where_sql=where_sql,
        )
    return summary


def _disambiguating_property_stats_for_spec(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    spec: dict[str, Any],
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "tenant_id": run.tenant_id,
        "project_id": run.project_id,
        "entity_type_name": contract.entity_type_name,
    }
    joins: list[str] = []
    selects: list[str] = []
    component_columns: list[str] = []
    for index, component in enumerate(spec.get("components") or []):
        column_name = f"component_{index}"
        component_columns.append(column_name)
        selects.append(
            f"{component_expression(session, component, index=index, joins=joins, params=params)} "
            f"AS {column_name}"
        )
    if not component_columns:
        return []
    where_sql = entity_where_sql(spec, params)
    return disambiguating_property_stats(
        session,
        params=params,
        selects=selects,
        joins=joins,
        component_columns=component_columns,
        where_sql=where_sql,
    )


def _empty_group_summary(*, component_count: int) -> dict[str, Any]:
    return {
        "component_count": component_count,
        "duplicate_blocks": 0,
        "largest_duplicate_block": 0,
        "candidate_pairs": 0,
        "divergent_payload_blocks": 0,
        "non_unique_blocks": 0,
        "largest_payload_variants": 0,
        "largest_divergent_duplicate_block": 0,
        "largest_exact_duplicate_block": 0,
    }
