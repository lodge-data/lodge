"""Promote the versions a branch trained for a promoted model.

Training records its run, the resulting version and any model card revision
under the model's branch label, not as ledger changes of their own. Promoting
the model asset used to leave all of them behind: Main received a model with
no versions, and the purge deleted the trained artifacts' records.

Metric points travel with their runs and declared datasets with their model.

Versions and card revisions are numbered per branch, so a model that Main kept
training after the fork would collide; they are appended after Main's own
numbers in the branch's order. Training and evaluation runs come along because
versions cite them. Releases and deployments do not: pointing a serving channel
at a version is a live operational decision that Main makes itself.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause, owned_by_clause
from backend.models.modeling.cards import ModelCardRevision
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.modeling.telemetry import ModelRunTelemetrySample
from backend.models.modeling.tracking import ModelDatasetLink, ModelRunMetric
from backend.modules.modeling.history_promotion import promote_model_history


def promote_model_versions(
    session: Session,
    *,
    branch_id: uuid.UUID,
    branch_model_id: uuid.UUID,
    main_model_id: uuid.UUID,
) -> None:
    with promote_model_history(
        session, branch_id=branch_id, source_model_id=branch_model_id, target_model_id=main_model_id
    ):
        run_ids = list(
            session.exec(
                select(ModelRun.id)
                .where(ModelRun.model_id == branch_model_id)
                .where(owned_by_clause(ModelRun, branch_id))
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        if run_ids:
            session.exec(  # type: ignore[call-overload]
                update(ModelRun)
                .where(col(ModelRun.id).in_(run_ids))
                .values(model_id=main_model_id, project_branch_id=None)
            )
            session.exec(  # type: ignore[call-overload]
                update(ModelRunTelemetrySample)
                .where(col(ModelRunTelemetrySample.run_id).in_(run_ids))
                .where(owned_by_clause(ModelRunTelemetrySample, branch_id))
                .values(project_branch_id=None)
            )
            session.exec(  # type: ignore[call-overload]
                update(ModelRunMetric)
                .where(col(ModelRunMetric.run_id).in_(run_ids))
                .where(owned_by_clause(ModelRunMetric, branch_id))
                .values(project_branch_id=None)
            )
        session.exec(  # type: ignore[call-overload]
            update(ModelDatasetLink)
            .where(col(ModelDatasetLink.model_id) == branch_model_id)
            .where(owned_by_clause(ModelDatasetLink, branch_id))
            .values(model_id=main_model_id, project_branch_id=None)
        )
        _append_after_main(
            session,
            ModelVersion,
            ModelVersion.version,
            branch_id=branch_id,
            branch_model_id=branch_model_id,
            main_model_id=main_model_id,
        )
        _append_after_main(
            session,
            ModelCardRevision,
            ModelCardRevision.revision,
            branch_id=branch_id,
            branch_model_id=branch_model_id,
            main_model_id=main_model_id,
            group_by_version=True,
        )


def _append_after_main(
    session: Session,
    model: Any,
    number: Any,
    *,
    branch_id: uuid.UUID,
    branch_model_id: uuid.UUID,
    main_model_id: uuid.UUID,
    group_by_version: bool = False,
) -> None:
    rows = list(
        session.exec(
            select(model)
            .where(col(model.model_id) == branch_model_id)
            .where(owned_by_clause(model, branch_id))
            .order_by(col(number), col(model.id))
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    bases: dict[Any, int] = {}
    for row in rows:
        group = row.model_version_id if group_by_version else None
        if group not in bases:
            query = (
                select(func.coalesce(func.max(number), 0))
                .where(col(model.model_id) == main_model_id)
                .where(main_owned_clause(model))
            )
            if group_by_version:
                query = query.where(col(model.model_version_id).is_not_distinct_from(group))
            bases[group] = int(
                session.exec(query.execution_options(include_all_project_branches=True)).one()
            )
        setattr(row, number.key, bases[group] + getattr(row, number.key))
        row.model_id = main_model_id
        row.project_branch_id = None
        session.add(row)
    session.flush()


__all__ = ["promote_model_versions"]
