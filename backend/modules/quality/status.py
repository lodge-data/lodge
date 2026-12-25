"""Derived per-asset quality status.

The rule/run tables are append-only evidence. Catalog/search need one
compact asset-level signal, and materializers need a pass/fail gate for
required upstream checks. This module keeps that derivation consistent.
"""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Iterable, Optional

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.operations.quality_runs import QualityRun
from backend.models.tables.data_quality_rules import DataQualityRule

AssetRef = tuple[str, uuid.UUID]


class QualityStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"
    NOT_RUN = "not_run"
    NO_RULES = "no_rules"


def normalize_quality_statuses(values: Optional[Iterable[str]]) -> tuple[QualityStatus, ...]:
    if not values:
        return ()
    statuses: list[QualityStatus] = []
    for value in values:
        try:
            status = QualityStatus(value)
        except ValueError:
            continue
        if status not in statuses:
            statuses.append(status)
    return tuple(statuses)


def _tenant_filter(stmt, model, tenant_id: Optional[uuid.UUID]):
    if tenant_id is None:
        return stmt.where(col(model.tenant_id).is_(None))
    return stmt.where(col(model.tenant_id) == tenant_id)


def _latest_runs_by_rule(
    session: Session,
    rule_ids: Iterable[uuid.UUID],
    *,
    tenant_id: Optional[uuid.UUID],
) -> dict[uuid.UUID, QualityRun]:
    ids = list(rule_ids)
    if not ids:
        return {}
    stmt = (
        select(QualityRun)
        .where(col(QualityRun.rule_id).in_(ids))
        .order_by(col(QualityRun.rule_id), col(QualityRun.ran_at).desc())
        .distinct(col(QualityRun.rule_id))
    )
    stmt = _tenant_filter(stmt, QualityRun, tenant_id)
    out: dict[uuid.UUID, QualityRun] = {}
    for run in session.scalars(stmt).all():
        if run.rule_id is not None:
            out[run.rule_id] = run
    return out


def quality_status_rows(refs: sa.FromClause) -> sa.Select:
    """One current status per governed asset, usable before pagination/facets."""
    rules = sa.inspect(DataQualityRule).local_table
    run = aliased(QualityRun)
    latest = (
        sa.select(col(run.outcome))
        .where(col(run.rule_id) == rules.c.id)
        .where(col(run.tenant_id).is_not_distinct_from(refs.c.tenant_id))
        .where(branch_scope_clause(run))
        .order_by(col(run.ran_at).desc())
        .limit(1)
        .lateral("latest_quality_outcome")
    )
    joined = refs.outerjoin(
        rules,
        sa.and_(
            rules.c.asset_kind == refs.c.kind,
            rules.c.asset_id == refs.c.id,
            rules.c.tenant_id.is_not_distinct_from(refs.c.tenant_id),
            rules.c.enabled.is_(True),
            branch_scope_clause(DataQualityRule),
        ),
    ).outerjoin(latest, sa.true())
    status = sa.case(
        (sa.func.count(rules.c.id) == 0, QualityStatus.NO_RULES.value),
        (sa.func.bool_or(latest.c.outcome == "fail"), QualityStatus.FAIL.value),
        (sa.func.bool_or(latest.c.outcome == "error"), QualityStatus.ERROR.value),
        (sa.func.bool_or(latest.c.outcome.is_(None)), QualityStatus.NOT_RUN.value),
        else_=QualityStatus.PASS.value,
    )
    return (
        sa.select(refs.c.kind, refs.c.id, refs.c.tenant_id, status.label("quality_status"))
        .select_from(joined)
        .group_by(refs.c.kind, refs.c.id, refs.c.tenant_id)
    )


def quality_status_for_assets(
    session: Session,
    refs: Iterable[AssetRef],
    *,
    tenant_id: Optional[uuid.UUID],
) -> dict[AssetRef, QualityStatus]:
    refs_list = [(str(kind), asset_id) for kind, asset_id in dict.fromkeys(refs)]
    if not refs_list:
        return {}
    values = (
        sa.func.unnest(
            sa.bindparam("quality_kinds", [kind for kind, _ in refs_list], type_=ARRAY(sa.String)),
            sa.bindparam(
                "quality_ids", [identity for _, identity in refs_list], type_=ARRAY(sa.Uuid)
            ),
        )
        .table_valued("kind", "id")
        .render_derived(name="quality_asset_refs")
    )
    scoped = sa.select(
        values.c.kind,
        values.c.id,
        sa.literal(tenant_id, type_=sa.Uuid).label("tenant_id"),
    ).cte("quality_assets")
    return {
        (row.kind, row.id): QualityStatus(row.quality_status)
        for row in session.execute(quality_status_rows(scoped))
    }


def failing_required_quality_rules(
    session: Session,
    refs: Iterable[AssetRef],
    *,
    tenant_id: Optional[uuid.UUID],
) -> list[DataQualityRule]:
    refs_list = [(str(kind), asset_id) for kind, asset_id in dict.fromkeys(refs)]
    if not refs_list:
        return []
    stmt = (
        select(DataQualityRule)
        .where(col(DataQualityRule.enabled).is_(True))
        .where(col(DataQualityRule.required).is_(True))
        .where(
            sa.tuple_(col(DataQualityRule.asset_kind), col(DataQualityRule.asset_id)).in_(refs_list)
        )
    )
    stmt = _tenant_filter(stmt, DataQualityRule, tenant_id)
    rules = list(session.scalars(stmt).all())
    latest = _latest_runs_by_rule(session, (rule.id for rule in rules), tenant_id=tenant_id)
    return [
        rule for rule in rules if latest.get(rule.id) is None or latest[rule.id].outcome != "pass"
    ]
