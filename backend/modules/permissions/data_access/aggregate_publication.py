"""Publish one atomic result with its complete private disclosure evidence."""

from __future__ import annotations

import json
import secrets
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlmodel import Session

from backend.models.operations.aggregate_jobs import AggregateJob
from backend.modules.permissions.data_access.aggregate_privacy import (
    DisclosureHistory,
    PrivacyPolicy,
    ReleasedCell,
    decide_release,
)
from backend.modules.permissions.data_access.aggregate_sources import CollectedSources
from backend.modules.permissions.data_access.store import intern_requirements


def disclosure_key(session: Session, policy_id: UUID) -> bytes:
    session.execute(
        text(
            "INSERT INTO lodge_private.access_aggregate_disclosure_keys(policy_id,secret) "
            "VALUES (:policy,:secret) ON CONFLICT (policy_id) DO NOTHING"
        ),
        {"policy": policy_id, "secret": secrets.token_bytes(32)},
    )
    return bytes(
        session.execute(
            text(
                "SELECT secret FROM lodge_private.access_aggregate_disclosure_keys "
                "WHERE policy_id=:p"
            ),
            {"p": policy_id},
        ).scalar_one()
    )


def _history(session: Session, policy: UUID) -> DisclosureHistory:
    cells: list[ReleasedCell] = []
    changes: list[frozenset[str]] = []
    for row in session.execute(
        text(
            "SELECT cells,changes FROM lodge_private.access_aggregate_disclosures "
            "WHERE policy_id=:p ORDER BY created_at,release_id"
        ),
        {"p": policy},
    ):
        for cell in row.cells:
            cells.append(
                ReleasedCell(
                    tuple(cell["group"]),
                    cell["value"],
                    {unit: tuple(values) for unit, values in cell["unit_values"].items()},
                    cell["min_units"],
                    cell["min_changed_units"],
                )
            )
        changes.extend(frozenset(units) for units in row.changes)
    return DisclosureHistory(tuple(cells), tuple(changes))


def persist_source_evidence(
    session: Session, job: AggregateJob, collected: CollectedSources
) -> None:
    session.execute(
        text(
            "INSERT INTO lodge_private.access_aggregate_job_evidence"
            "(job_id,source_manifest,source_evidence) "
            "VALUES (:id,CAST(:manifest AS jsonb),CAST(:evidence AS jsonb))"
        ),
        {
            "id": job.id,
            "manifest": json.dumps(collected.manifest),
            "evidence": json.dumps(collected.evidence),
        },
    )


def publish_result(
    session: Session, job: AggregateJob, authorization: Any, collected: CollectedSources
) -> None:
    definition = authorization.definition
    privacy = definition.privacy
    policy = PrivacyPolicy(
        definition.metric.operation,
        privacy.min_distinct_units,
        privacy.max_contributions_per_unit,
        Decimal(str(privacy.max_dominance)),
        privacy.min_changed_units,
        (Decimal(str(privacy.value_bounds[0])), Decimal(str(privacy.value_bounds[1])))
        if privacy.value_bounds is not None
        else None,
    )
    decision = decide_release(
        collected.contributions, policy, _history(session, privacy.disclosurepolicy)
    )
    audience_tuple = intern_requirements(
        session, job.project_id, definition.resultaudience.requirements()
    )
    public_result = {
        "operation": definition.metric.operation,
        "property": definition.metric.property,
        "group_by": list(definition.group_by),
        "cells": [{"group": list(cell.group), "value": cell.value} for cell in decision.cells],
    }
    session.execute(
        text(
            "INSERT INTO access_aggregate_releases"
            "(id,tenant_id,project_id,rule_id,version,access_tuple_id,result) "
            "VALUES (:id,:tenant,:p,:rule,:version,:tuple,CAST(:result AS jsonb))"
        ),
        {
            "id": job.id,
            "tenant": job.tenant_id,
            "p": job.project_id,
            "rule": job.rule_id,
            "version": job.version,
            "tuple": audience_tuple,
            "result": json.dumps(public_result),
        },
    )
    private_cells = [
        {
            "group": list(cell.group),
            "value": cell.value,
            "unit_values": cell.unit_values,
            "min_units": cell.min_units,
            "min_changed_units": cell.min_changed_units,
        }
        for cell in decision.cells
    ]
    session.execute(
        text(
            "INSERT INTO lodge_private.access_aggregate_disclosures"
            "(release_id,policy_id,cells,changes,authority_inputs) "
            "VALUES (:id,:policy,CAST(:cells AS jsonb),CAST(:changes AS jsonb),"
            "lodge_private.aggregate_authority_inputs(:p,:actor))"
        ),
        {
            "id": job.id,
            "policy": privacy.disclosurepolicy,
            "cells": json.dumps(private_cells),
            "changes": json.dumps([sorted(units) for units in decision.changes]),
            "p": job.project_id,
            "actor": authorization.actor.user_id,
        },
    )


def read_result(session: Session, project_id: UUID, rule_id: UUID) -> dict[str, Any] | None:
    """RLS applies current audience, approval, source and authority checks."""
    result = (
        session.execute(
            text(
                "SELECT id,rule_id,version,published_at,result FROM access_aggregate_releases "
                "WHERE project_id=:p AND rule_id=:rule ORDER BY published_at DESC,id DESC LIMIT 1"
            ),
            {"p": project_id, "rule": rule_id},
        )
        .mappings()
        .one_or_none()
    )
    return dict(result) if result is not None else None
