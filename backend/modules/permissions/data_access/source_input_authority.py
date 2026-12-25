"""Admit only an exact, currently leased run of an approved, unchanged mapping.

A mapping approval covers the mapping's later syncs, so a run is admitted with
its own revision, not the one reviewed when the approval was granted. A branch
mapping's runs are admitted only on its own branch, while that branch is open.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.data_access.input_approvals import (
    approvable_mapping_sql,
    current_approvals,
    mapping_revision_sql,
)
from backend.modules.permissions.data_access.rule_store import get_rule


@dataclass(frozen=True)
class SourceInputAdmission:
    actor_id: uuid.UUID
    run_id: uuid.UUID
    lease_token: uuid.UUID
    approvals: tuple[uuid.UUID, ...]

    def authorize(
        self, session: Session, project: uuid.UUID, kind: str, targets: Iterable[uuid.UUID]
    ) -> None:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
            {"p": project},
        )
        identifiers = list(targets)
        for approval in self.approvals:
            rule_id = session.scalar(
                text("SELECT rule_id FROM access_input_approvals WHERE id=:id"), {"id": approval}
            )
            if rule_id is None or approval not in current_approvals(
                session, get_rule(session, project, rule_id)
            ):
                continue
            bound = [
                f"{approval}:{self.run_id}:{self.lease_token}:{kind}:{identifier}"
                for identifier in identifiers
            ]
            for start in range(0, len(bound), 1000):
                authorize_admin_transaction(
                    session,
                    project,
                    self.actor_id,
                    operation="source_inputs",
                    targets=bound[start : start + 1000],
                )


def source_input_admission(
    session: Session,
    project: uuid.UUID,
    actor_id: uuid.UUID | None,
    *,
    run_id: uuid.UUID | None,
    lease_token: uuid.UUID | None,
    mapping_id: uuid.UUID | None,
    materialization_id: uuid.UUID | None,
) -> SourceInputAdmission | None:
    if run_id is None or lease_token is None or mapping_id is None or materialization_id is None:
        return None
    owner = session.scalar(
        text(
            "SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid,c.relowner,'USAGE') "
            "FROM pg_roles r JOIN pg_class c ON "
            "c.oid='access_rules'::regclass WHERE r.rolname=current_user"
        )
    )
    if not owner:
        raise PermissionError("Approved source admission requires the trusted worker")
    valid = session.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM tabular_ontology_materialization_runs r "
            "JOIN tabular_ontology_mappings m ON m.id=r.mapping_id AND m.project_id=r.project_id "
            "JOIN asset_materializations a ON a.id=:materialization WHERE "
            "r.id=:run AND r.project_id=:p "
            "AND r.mapping_id=:mapping AND "
            f"{same_scope_sql('r.project_branch_id', 'm.project_branch_id')} AND "
            f"{approvable_mapping_sql('m')} AND "
            "r.actor_id IS NOT DISTINCT FROM :actor "
            "AND r.cancel_requested_at IS NULL AND (r.deadline_at IS NULL "
            "OR r.deadline_at>statement_timestamp()) "
            "AND r.lease_token=:lease AND "
            "r.lease_expires_at>statement_timestamp() AND r.status IN "
            "('running','stalled') "
            "AND a.project_id=:p AND a.tenant_id IS NOT DISTINCT FROM "
            "r.tenant_id AND "
            f"{mapping_revision_sql('m', 'a')} "
            "AND a.asset_kind='datatable' AND a.asset_id=r.datatable_id "
            "AND a.metadata_json->>'transaction_id'=r.source_transaction_id::text)"
        ),
        {
            "run": run_id,
            "p": project,
            "mapping": mapping_id,
            "materialization": materialization_id,
            "actor": actor_id,
            "lease": lease_token,
        },
    )
    if not valid:
        return None
    rows = session.execute(
        text(
            "SELECT id,rule_id,actor_id FROM access_input_approvals WHERE project_id=:p "
            "AND source_kind='mapping' AND mapping_id=:m AND "
            "completed_at IS NOT NULL AND revoked_at IS NULL"
        ),
        {"p": project, "m": mapping_id},
    ).all()
    allowed = []
    for identifier, rule, approver in rows:
        stored = get_rule(session, project, rule)
        if stored.enabled and identifier in current_approvals(session, stored):
            allowed.append(identifier)
            if actor_id is None:
                actor_id = approver
    if not allowed or actor_id is None:
        return None
    persisted_actor(session, project, actor_id)
    return SourceInputAdmission(actor_id, run_id, lease_token, tuple(allowed))
