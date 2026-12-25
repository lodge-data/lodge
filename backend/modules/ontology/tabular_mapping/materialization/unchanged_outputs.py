"""Bounded verification of already persisted compiled entity outputs.

This compares actual products, so failed runs and reclaimed scratch require no
special trust. Source preparation and every current-run observation still run.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from typing import Any, cast

from sqlalchemy import select
from sqlmodel import Session

from backend.core.observability.sql_operation_counter import measured_sql_rows
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.identifiers.persistence import (
    _STABLE_COLUMNS as CLAIM_COLUMNS,
)
from backend.modules.ontology.tabular_mapping.identifiers.persistence import (
    identifier_claim_logical_key as _claim_key,
)
from backend.modules.ontology.tabular_mapping.identifiers.run_dedup import record_observed_claim_ids
from backend.modules.ontology.tabular_mapping.materialization.entity_contribution_writes import (
    _STABLE_COLUMNS as CONTRIBUTION_COLUMNS,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entity_updates import (
    _STABLE_SCALAR_COLUMNS,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    StageTimings,
    record_stage_timing,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

_WINDOW = 5_000
# Scope values are constants: == emits indexable equality or IS NULL.
# IS NOT DISTINCT FROM would leave project scope as a residual index filter.
_SCOPE = ("project_id", "tenant_id", "project_branch_id")
_ENTITY_COLUMNS = tuple(
    dict.fromkeys(
        (
            "id",
            *_SCOPE,
            *_STABLE_SCALAR_COLUMNS,
            "canonical_name",
            "entity_type",
            "output_locator",
            "archived_at",
            "aliases",
            "properties",
            "context_summary",
        )
    )
)


def _equal(left: Any, right: Any) -> bool:
    """JSONB value equality preserves boolean/number types, unlike Python ==."""
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _equal(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _equal(a, b) for a, b in zip(left, right, strict=True)
        )
    return left == right


def _properties(value: dict[str, Any]) -> dict[str, Any]:
    result = dict(value or {})
    if isinstance(result.get("_tabular"), dict):
        result["_tabular"] = dict(result["_tabular"])
        result["_tabular"].pop("source_transaction_id", None)
    return result


def _entity_equal(old: dict[str, Any], new: dict[str, Any]) -> bool:
    stored, expected = _properties(old["properties"]), _properties(new["properties"])
    return (
        old["archived_at"] is None
        and all(
            _equal(old[key], new[key])
            for key in (
                *_SCOPE,
                *_STABLE_SCALAR_COLUMNS,
                "canonical_name",
                "entity_type",
                "output_locator",
            )
        )
        and new["canonical_name"] in (old["aliases"] or [])
        and (old["context_summary"] is not None or new["context_summary"] is None)
        and _equal({**stored, **expected}, stored)
    )


def _filter_by_id(
    session: Session,
    values: list[dict[str, Any]],
    model: Any,
    equal: Callable[[dict[str, Any], dict[str, Any]], bool],
) -> int:
    counts = Counter(value["id"] for value in values)
    expected = {value["id"]: value for value in values if counts[value["id"]] == 1}
    table = model.__table__
    columns = _ENTITY_COLUMNS if model is Entity else ("id", *CONTRIBUTION_COLUMNS)
    skipped = set()
    groups: dict[tuple[Any, ...], list[Any]] = defaultdict(list)
    for key, value in expected.items():
        groups[tuple(value[column] for column in _SCOPE)].append(key)
    for scope, ids in sorted(groups.items(), key=lambda item: str(item[0])):
        ids.sort(key=str)
        for offset in range(0, len(ids), _WINDOW):
            statement = (
                select(*(table.c[column] for column in columns))
                .where(
                    table.c.id.in_(ids[offset : offset + _WINDOW]),
                    *(
                        table.c[column] == value
                        for column, value in zip(_SCOPE, scope, strict=True)
                    ),
                )
                .order_by(table.c.id)
                # Exclude concurrent updates/deletes without blocking FK key shares.
                .with_for_update(key_share=True)
            )
            for row in session.execute(statement).mappings():
                old = dict(row)
                if equal(old, expected[old["id"]]):
                    skipped.add(old["id"])
    values[:] = [value for value in values if value["id"] not in skipped]
    return len(skipped)


def _filter_claims(session: Session, values: list[dict[str, Any]], result: MaterializedRows) -> int:
    # Caller holds the same scope advisory lock as claim writers/revocation.
    # Multiple active counterparts require the normal duplicate-revoke writer.
    expected = {_claim_key(value): value for value in values}
    duplicates = Counter(_claim_key(value) for value in values)
    matched: Counter[tuple[Any, ...]] = Counter()
    equal: set[tuple[Any, ...]] = set()
    actual_ids = {}
    table = cast(Any, EntityIdentifierClaim).__table__
    groups: dict[tuple[Any, ...], set[Any]] = defaultdict(set)
    for value in values:
        groups[tuple(value[column] for column in _SCOPE)].add(value["entity_id"])
    for scope, entity_ids in groups.items():
        ids = sorted(entity_ids, key=str)
        for offset in range(0, len(ids), _WINDOW):
            statement = (
                select(table)
                .where(
                    table.c.entity_id.in_(ids[offset : offset + _WINDOW]),
                    table.c.revoked_at.is_(None),
                    table.c.metadata_json["source"].astext.in_(
                        [
                            "tabular_mapping.identity_resolution",
                            "tabular_mapping.identity_resolution.backfill",
                        ]
                    ),
                    *(
                        table.c[column] == value
                        for column, value in zip(_SCOPE, scope, strict=True)
                    ),
                )
                .execution_options(yield_per=_WINDOW)
            )
            for row in measured_sql_rows(session.execute(statement).mappings().partitions(_WINDOW)):
                old = dict(row)
                key = _claim_key(old)
                if key not in expected:
                    continue
                matched[key] += 1
                if all(
                    _equal(old.get(column), expected[key].get(column)) for column in CLAIM_COLUMNS
                ):
                    equal.add(key)
                    actual_ids[key] = old["id"]
    skipped = {key for key in equal if matched[key] == duplicates[key] == 1}

    observed = record_observed_claim_ids(session, result, {actual_ids[key] for key in skipped})
    result.identifier_claim_count = max(0, result.identifier_claim_count + observed - len(skipped))
    values[:] = [value for value in values if _claim_key(value) not in skipped]
    return len(skipped)


def discard_unchanged_outputs(
    session: Session, result: MaterializedRows, timings: StageTimings
) -> None:
    """Remove only physically redundant payloads after first-seen/lock ownership."""
    if not result.verify_unchanged_outputs or session.get_bind().dialect.name != "postgresql":
        return
    for name, values, compare in (
        (
            "entities",
            result.pending_existing_entity_update_values,
            lambda: _filter_by_id(
                session, result.pending_existing_entity_update_values, Entity, _entity_equal
            ),
        ),
        (
            "contributions",
            result.pending_tabular_contribution_values,
            lambda: _filter_by_id(
                session,
                result.pending_tabular_contribution_values,
                EntityTabularContribution,
                lambda old, new: all(
                    _equal(old.get(key), new.get(key)) for key in CONTRIBUTION_COLUMNS
                ),
            ),
        ),
        (
            "claims",
            result.pending_identifier_claim_values,
            lambda: _filter_claims(session, result.pending_identifier_claim_values, result),
        ),
    ):
        if not values:
            continue
        started = start_stage()
        examined = len(values)
        skipped = compare()
        record_stage_timing(timings, f"unchanged_outputs.{name}.compare", started, items=examined)
        timings.record(f"unchanged_outputs.{name}.skipped", 0.0, items=skipped)
