"""Current authority and exact semantic evidence for grant-driving content."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql, same_scope_sql
from backend.modules.permissions.data_access.authority import (
    Action,
    Actor,
    Need,
    needs_of,
    require,
)
from backend.modules.permissions.data_access.configuration_writes import (
    authorize_configuration_write,
)
from backend.modules.permissions.data_access.evaluation import Record
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.data_access.rule_store import StoredRule, _expressions
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    FieldValues,
    GrantRule,
    IdentifierValues,
    RelatedValues,
)


def input_review_required(rule: ClassificationRule | GrantRule) -> bool:
    """Whether the rule reads mutable content that a person must approve before it counts.

    A classification rule reading record fields, identifiers or relationships,
    or selecting records by anything but their id, needs reviewed inputs. A
    linked-record grant rule reads the records that represent each person.
    """
    if isinstance(rule, GrantRule):
        return rule.selector.source == "linked_entity"
    return any(condition.path != ("id",) for condition in rule.selector.conditions) or any(
        isinstance(expression, (FieldValues, IdentifierValues, RelatedValues))
        for expression in _expressions(rule)
    )


def approve_existing_inputs(
    session: Session, project_id: uuid.UUID, actor: Actor, stored: StoredRule
) -> uuid.UUID:
    """Approve the content a saved rule reads today, as this accountable person."""
    return request_input_approval(session, project_id, actor, stored, "existing", None, None)


def approve_mapping_inputs(
    session: Session,
    project_id: uuid.UUID,
    actor: Actor,
    stored: StoredRule,
    mapping_id: uuid.UUID,
    materialization_id: uuid.UUID,
) -> uuid.UUID:
    """Approve one exact mapping revision as a source the rule may read, as this person."""
    return request_input_approval(
        session, project_id, actor, stored, "mapping", mapping_id, materialization_id
    )


def request_input_approval(
    session: Session,
    project_id: uuid.UUID,
    actor: Actor,
    stored: StoredRule,
    kind: str,
    mapping_id: uuid.UUID | None,
    materialization_id: uuid.UUID | None,
) -> uuid.UUID:
    """Ask the worker to review the rule's inputs from one source, as this person."""
    require(session, project_id, actor, input_needs(session, stored))
    authorize_configuration_write(
        session, project_id, actor.user_id, operation="rules", targets=[str(stored.id)]
    )
    return uuid.UUID(
        str(
            session.scalar(
                text(
                    "SELECT lodge_request_access_input_approval(:p,:r,:v,:kind,"
                    ":mapping,:materialization)"
                ),
                {
                    "p": project_id,
                    "r": stored.id,
                    "v": stored.version,
                    "kind": kind,
                    "mapping": mapping_id,
                    "materialization": materialization_id,
                },
            )
        )
    )


def revoke_input_approval(
    session: Session, project_id: uuid.UUID, actor: Actor, stored: StoredRule, approval: uuid.UUID
) -> bool:
    """Revoke one approval of the rule's inputs, as this person. False when it is gone."""
    require(session, project_id, actor, needs_of(session, project_id, stored.rule))
    authorize_configuration_write(
        session, project_id, actor.user_id, operation="rules", targets=[str(stored.id)]
    )
    return bool(
        session.scalar(
            text("SELECT lodge_revoke_access_input_approval(:p,:r,:id)"),
            {"p": project_id, "r": stored.id, "id": approval},
        )
    )


def input_needs(session: Session, stored: StoredRule) -> set[Need]:
    needs = needs_of(session, stored.project_id, stored.rule)
    if isinstance(stored.rule, ClassificationRule):
        needs.update(Need(Action.REMOVE, need.dimension_id, need.key_id) for need in list(needs))
    return needs


def current_approvals(session: Session, stored: StoredRule) -> list[uuid.UUID]:
    """A revoked approver or changed source cannot keep authorizing derived keys."""
    rows = session.execute(
        text(
            "SELECT a.id,a.actor_id,a.source_kind,"
            "a.source_snapshot FROM access_input_approvals a JOIN access_rules r "
            "ON r.id=a.rule_id AND r.enabled AND r.version=a.rule_version "
            "AND r.definition=a.rule_definition WHERE a.rule_id=:r AND a.project_id=:p AND "
            "a.rule_version=:v AND a.completed_at IS NOT NULL AND a.revoked_at IS NULL "
            "AND (a.source_kind<>'mapping' OR EXISTS (SELECT 1 FROM tabular_ontology_mappings m "
            "WHERE m.id=a.mapping_id AND m.project_id=a.project_id AND "
            f"{_current_mapping_sql()}))"
        ),
        {"r": stored.id, "v": stored.version, "p": stored.project_id},
    ).mappings()
    allowed = []
    needs = input_needs(session, stored)
    checked: dict[uuid.UUID, bool] = {}
    for row in rows:
        actor_id = row["actor_id"]
        if row["source_kind"] == "migration":
            conversion = row["source_snapshot"].get("conversion", {})
            if (
                actor_id is None
                and conversion.get("revision") in {"0705", "0706"}
                and str(conversion.get("transaction", "")).isdecimal()
            ):
                verified = session.scalar(
                    text(
                        "SELECT EXISTS(SELECT 1 FROM lodge_private.policy_conversion_inputs p "
                        "JOIN access_input_approvals a ON a.id=p.approval_id "
                        "WHERE p.approval_id=:a AND p.rule_id=:r AND p.rule_version=:v "
                        "AND p.project_id=:project "
                        "AND p.tenant_id IS NOT DISTINCT FROM a.tenant_id "
                        "AND p.rule_definition=a.rule_definition "
                        "AND p.conversion_context=a.source_snapshot->'conversion' "
                        "AND p.approval_id::text=a.source_snapshot->>'evidence_id')"
                    ),
                    {
                        "a": row["id"],
                        "r": stored.id,
                        "v": stored.version,
                        "project": stored.project_id,
                    },
                )
                if verified:
                    allowed.append(row["id"])
            continue
        if actor_id not in checked:
            try:
                actor = persisted_actor(session, stored.project_id, actor_id)
                require(session, stored.project_id, actor, needs)
                checked[actor_id] = True
            except PermissionError:
                checked[actor_id] = False
        if not checked[actor_id]:
            continue
        allowed.append(row["id"])
    return allowed


def confirmed_mapping_rules(
    session: Session, project_id: uuid.UUID, mapping_ids: Sequence[uuid.UUID]
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(mapping, rule) pairs where an enabled rule's current version confirmed the mapping.

    The confirmation is finished and not revoked. Whether it still counts for
    the mapping as it is now is ``current_approvals``' answer.
    """
    if not mapping_ids:
        return []
    return [
        (row.mapping_id, row.rule_id)
        for row in session.execute(
            text(
                "SELECT DISTINCT a.mapping_id,a.rule_id FROM access_input_approvals a "
                "JOIN access_rules r ON r.id=a.rule_id AND r.enabled "
                "AND r.version=a.rule_version AND r.definition=a.rule_definition "
                "WHERE a.project_id=:p AND a.source_kind='mapping' "
                "AND a.mapping_id=ANY(:ids) AND a.completed_at IS NOT NULL "
                "AND a.revoked_at IS NULL"
            ),
            {"p": project_id, "ids": list(mapping_ids)},
        )
    ]


def approvable_mapping_sql(alias: str) -> str:
    """SQL true when a mapping is on Main or on an active branch of its project.

    A branch mapping's approval is scoped to its branch: it holds only while
    that branch is open. A merge relabels the mapping onto Main, which changes
    the approved row, so Main needs its own approval afterwards.
    """
    return (
        f"({main_owned_sql(alias, table='tabular_ontology_mappings')} OR EXISTS("
        "SELECT 1 FROM project_branches mapping_branch WHERE "
        f"{same_scope_sql('mapping_branch.id', f'{alias}.project_branch_id')} "
        f"AND mapping_branch.project_id={alias}.project_id "
        "AND mapping_branch.status='active' AND mapping_branch.archived_at IS NULL))"
    )


def mapping_revision_sql(mapping: str, materialization: str) -> str:
    """SQL true when a datatable revision is one a mapping may read: Main's or its branch's."""
    return (
        f"({main_owned_sql(materialization, table='asset_materializations')} OR "
        f"{same_scope_sql(f'{materialization}.project_branch_id', f'{mapping}.project_branch_id')})"
    )


def listed_approvals(
    session: Session, project_id: uuid.UUID, rule_id: uuid.UUID
) -> list[dict[str, object]]:
    """Every approval of a rule, newest first, with its job and whether it still counts.

    ``sheet_changed`` marks a sheet approval whose mapping changed after it was
    given, the same test ``current_approvals`` applies, so the page can say it
    no longer counts.
    """

    rows = session.execute(
        text(
            "SELECT a.id,a.rule_version,a.source_kind,a.mapping_id,"
            "a.materialization_id,a.completed_at,a.revoked_at,a.created_at,"
            "coalesce(u.display_name,u.email) AS actor_name,m.name AS source_name,"
            "source_branch.name AS source_branch_name,"
            "job.id AS job_id,job.status AS job_status,job.processed,job.total,"
            "job.started_at,"
            "(a.source_kind='mapping' AND a.revoked_at IS NULL AND NOT coalesce("
            f"{_current_mapping_sql()},false)) AS sheet_changed "
            "FROM access_input_approvals a LEFT JOIN users u ON "
            "u.id=a.actor_id LEFT JOIN tabular_ontology_mappings m ON "
            "m.id=a.mapping_id "
            # The branch the mapping was approved on, kept after a merge relabels it.
            "LEFT JOIN project_branches source_branch ON source_branch.id="
            "CAST(a.source_snapshot->'mapping'->>'project_branch_id' AS uuid) "
            "LEFT JOIN LATERAL(SELECT w.id,w.status,w.processed,w.total,w.started_at FROM "
            "access_work w WHERE w.project_id=a.project_id AND "
            "w.kind='input_approve' AND "
            "w.payload->>'approval_id'=a.id::text ORDER BY w.created_at "
            "DESC LIMIT 1) job ON true "
            "WHERE a.project_id=:p AND a.rule_id=:r ORDER BY a.created_at DESC,a.id"
        ),
        {"p": project_id, "r": rule_id},
    ).mappings()
    return [dict(row) for row in rows]


def _current_mapping_sql() -> str:
    """Use the same input identity for grant evaluation and the approvals list."""
    return (
        f"m.status='active' AND {approvable_mapping_sql('m')} AND "
        "public.lodge_mapping_input(a.source_snapshot->'mapping')="
        "public.lodge_mapping_input(to_jsonb(m))"
    )


def approval_admitter(
    session: Session,
    stored: StoredRule,
    *,
    withdrawn: frozenset[uuid.UUID] = frozenset(),
    earlier: bool = False,
) -> Callable[[str, Sequence[Record]], list[Record]]:
    """Admit records through the rule's current approvals, verified once per pass.

    `earlier` instead admits an input that any approval of this rule version
    reviewed, current or not, and that is unchanged since: it tells a withdrawn
    approval apart from new or changed data. It never authorizes new access.

    Verifying an approval re-checks its approver's authority and its mapping
    row, a query each. One rule pass admits inputs for every record and every
    related record it traverses, so re-verifying on each call ran those
    queries per record while the pass held the project's access lock. A pass
    that writes access runs in one transaction under that lock, and revoking
    an approval or narrowing its mapping takes the same lock first, so the
    approvals cannot change before the pass ends. A preview, which writes
    nothing, sees them as of its first check. They are read on the first
    call, so a pass that never reads inputs never verifies them.
    """
    approvals: list[uuid.UUID] | None = None
    definition = stored.rule.model_dump_json()

    def admit(kind: str, records: Sequence[Record]) -> list[Record]:
        nonlocal approvals
        if not records:
            return []
        if earlier:
            return _evidenced(session, stored, definition, kind, records, None)
        if approvals is None:
            approvals = [
                approval
                for approval in current_approvals(session, stored)
                if approval not in withdrawn
            ]
        return _evidenced(session, stored, definition, kind, records, approvals)

    return admit


def _evidenced(
    session: Session,
    stored: StoredRule,
    definition: str,
    kind: str,
    records: Sequence[Record],
    approvals: list[uuid.UUID] | None,
) -> list[Record]:
    """Use complete rows loaded by the worker; caller-supplied provenance is never proof.

    `approvals` None accepts evidence from any approval of the rule version.
    """
    if approvals is not None and not approvals:
        return []
    found = set(
        session.scalars(
            text(
                "SELECT (item->>'id')::uuid FROM jsonb_array_elements(CAST(:rows AS jsonb)) item "
                "JOIN lodge_private.access_input_evidence e ON "
                "e.target_id=(item->>'id')::uuid AND e.target_kind=:kind "
                "WHERE e.rule_id=:r AND e.rule_version=:v "
                "AND (CAST(:approvals AS uuid[]) IS NULL OR e.approval_id=ANY(:approvals)) "
                "AND e.semantic_digest=lodge_private.access_input_digest("
                "CAST(:definition AS jsonb),:kind,item)"
            ),
            {
                "rows": json.dumps(records, default=str),
                "kind": kind,
                "r": stored.id,
                "v": stored.version,
                "approvals": approvals,
                "definition": definition,
            },
        )
    )
    return [record for record in records if uuid.UUID(str(record["id"])) in found]


def attest_batch(
    session: Session, approval: uuid.UUID, kind: str, records: Sequence[Record]
) -> int:
    if not records:
        return 0
    return (
        session.scalar(
            text("SELECT lodge_private.attest_access_inputs(:approval,:kind,CAST(:rows AS jsonb))"),
            {"approval": approval, "kind": kind, "rows": json.dumps(records, default=str)},
        )
        or 0
    )
