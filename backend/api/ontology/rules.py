"""Operator-facing REST for operational rules and their firing history.

The agent authors rules through its own control tool; this is the surface a
person uses to see what the project does on its own, and to arm or disarm it.
Read endpoints take ``operation.rule.read``; arming takes
``operation.rule.write``, which is govern grade because enabling a rule changes
what happens without anyone watching.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleFiring,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy, visible_row_for_kind

router = APIRouter()

#: A firing page an operator scans, not an export.
_MAX_FIRINGS = 100


class OperationalRuleRead(BaseModel):
    id: uuid.UUID
    name: str
    description: Optional[str] = None
    entity_type: str
    trigger_kind: str
    trigger_config: dict[str, Any]
    condition: dict[str, Any]
    effect_kind: str
    operation_type_id: uuid.UUID
    parameter_bindings: dict[str, Any]
    enabled: bool
    #: What the author says a firing of this rule means. The runtime may
    #: escalate it per firing; see ``modules/ontology/rules/severity``.
    severity: str
    timezone_name: str
    next_fire_at: Optional[datetime] = None
    last_fired_bucket: Optional[datetime] = None
    project_branch_id: Optional[uuid.UUID] = None


class OperationalRuleFiringRead(BaseModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    entity_id: Optional[uuid.UUID] = None
    occurrence_key: str
    status: str
    operation_run_id: Optional[uuid.UUID] = None
    error: Optional[str] = None
    retry_count: int
    created_at: Optional[datetime] = None


class SetRuleEnabledRequest(BaseModel):
    enabled: bool


class OperationalRuleWrite(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: Optional[str] = None
    entity_type: str = Field(min_length=1, max_length=64)
    trigger_kind: str = Field(min_length=1, max_length=32)
    trigger_config: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Trigger-specific fields: schedule uses schedule (cron) and optional state; "
            "state_dwell uses state and threshold_seconds; property_changed uses property; "
            "all triggers accept timezone as an IANA timezone, default UTC."
        ),
    )
    condition: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Filter as {'property': 'response_due', 'op': 'lt', "
            "'value': {'relative': 'today'}}. Ordered comparisons support numbers, ISO dates, "
            "timezone-aware ISO datetimes, {'relative': 'today'} in the rule timezone, "
            "and {'relative': 'now'} as a UTC instant. Date and datetime types cannot be mixed."
        ),
    )
    effect_kind: str = Field(default="propose_operation", max_length=32)
    operation_type_id: uuid.UUID
    parameter_bindings: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Each operation parameter is a scalar literal or exactly one of "
            "{'literal': value}, {'property': 'name'}, {'event': 'name'}, "
            "{'record': 'id' or 'name'} for the object itself, or {'linked': "
            "{'relationship': 'name', 'property': 'name'}} for the object linked last by that "
            "relationship; 'direction': 'in' follows it backwards, and 'record' in place of "
            "'property' takes the linked object's ID or name."
        ),
    )
    severity: str = Field(default="warning", max_length=16)


class OperationalRuleCreate(OperationalRuleWrite):
    project_id: uuid.UUID


@router.post(
    "/operational-rules",
    response_model=OperationalRuleRead,
    status_code=status.HTTP_201_CREATED,
)
def create_operational_rule(
    body: OperationalRuleCreate,
    user: AuthUser = Depends(get_current_user),
) -> OperationalRuleRead:
    from backend.api.deps import verify_project_access
    from backend.modules.ontology.rules.authorship import (
        OperationalRuleValidationError,
        write_operational_rule,
    )

    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "operation.rule.write")
        project = verify_project_access(session, body.project_id, user)
        try:
            rule = write_operational_rule(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=parse_actor(user),
                values=body.model_dump(exclude={"project_id"}),
            )
        except (OperationalRuleValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        session.refresh(rule)
        return OperationalRuleRead.model_validate(rule, from_attributes=True)


@router.put("/operational-rules/{rule_id}", response_model=OperationalRuleRead)
def update_operational_rule(
    rule_id: uuid.UUID,
    body: OperationalRuleWrite,
    user: AuthUser = Depends(get_current_user),
) -> OperationalRuleRead:
    from backend.modules.ontology.rules.authorship import (
        OperationalRuleValidationError,
        write_operational_rule,
    )

    with get_session() as session:
        rule = session.get(OperationalRule, rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="operational rule not found")
        verify_project_capability(session, rule.project_id, user, "operation.rule.write")
        parse_actor(user)
        try:
            rule = write_operational_rule(
                session,
                project_id=rule.project_id,
                tenant_id=rule.tenant_id,
                actor_id=rule.created_by,
                values=body.model_dump(),
                rule=rule,
            )
        except (OperationalRuleValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        session.refresh(rule)
        return OperationalRuleRead.model_validate(rule, from_attributes=True)


@router.get("/operational-rules", response_model=list[OperationalRuleRead])
def list_operational_rules(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> list[OperationalRuleRead]:
    """Every armed and unarmed rule in the project."""
    with get_session() as session:
        verify_project_capability(session, project_id, user, "operation.rule.read")
        rows = session.exec(
            select(OperationalRule)
            .where(col(OperationalRule.project_id) == project_id)
            .where(col(OperationalRule.archived_at).is_(None))
            .order_by(col(OperationalRule.created_at).desc())
        ).all()
        return [OperationalRuleRead.model_validate(row, from_attributes=True) for row in rows]


@router.get(
    "/operational-rules/{rule_id}/firings",
    response_model=list[OperationalRuleFiringRead],
)
def list_rule_firings(
    rule_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=_MAX_FIRINGS),
    user: AuthUser = Depends(get_current_user),
) -> list[OperationalRuleFiringRead]:
    """What this rule has actually done, newest first.

    Includes skipped firings. A rule that keeps refusing to propose is the
    thing an operator most needs to see, and it is invisible if the view only
    shows successes.
    """
    with get_session() as session:
        rule = session.get(OperationalRule, rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="operational rule not found")
        verify_project_capability(session, rule.project_id, user, "operation.rule.read")
        rows = session.exec(
            select(OperationalRuleFiring)
            .where(col(OperationalRuleFiring.rule_id) == rule_id)
            .order_by(col(OperationalRuleFiring.created_at).desc())
            .limit(limit)
        ).all()
        return [OperationalRuleFiringRead.model_validate(row, from_attributes=True) for row in rows]


@router.post("/operational-rules/{rule_id}/enabled", response_model=OperationalRuleRead)
def set_operational_rule_enabled(
    rule_id: uuid.UUID,
    body: SetRuleEnabledRequest,
    user: AuthUser = Depends(get_current_user),
) -> OperationalRuleRead:
    """Arm or disarm a rule.

    Govern grade, not write: arming one changes what the project does when
    nobody is looking, which is a different kind of decision from editing a
    document.
    """
    with get_session() as session:
        rule = session.get(OperationalRule, rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="operational rule not found")
        verify_project_capability(session, rule.project_id, user, "operation.rule.write")
        parse_actor(user)
        from backend.modules.ontology.rules.authorship import (
            set_rule_enabled as set_rule_enabled_state,
        )
        from backend.modules.ontology.rules.authorship import validate_rule_for_enable

        if body.enabled:
            try:
                validate_rule_for_enable(session, rule)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        rule = ensure_working_copy(
            session, rule, resource_kind="operational_rule", display_name=rule.name
        )
        set_rule_enabled_state(rule, body.enabled)
        session.add(rule)
        session.commit()
        session.refresh(rule)
        return OperationalRuleRead.model_validate(rule, from_attributes=True)


@router.delete("/operational-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_operational_rule(
    rule_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Remove a rule: it is disarmed and archived, and its firing history is kept.

    Repeating the call is a no-op. On a branch (X-Lodge-Branch-Id) a Main rule is
    removed only in the branch until it merges.
    """
    with get_session() as session:
        rule = visible_row_for_kind(
            session, OperationalRule, rule_id, resource_kind="operational_rule"
        )
        if rule is None:
            raise HTTPException(status_code=404, detail="operational rule not found")
        verify_project_capability(session, rule.project_id, user, "operation.rule.write")
        if rule.archived_at is not None:
            return
        actor_id = parse_actor(user)
        try:
            rule = ensure_working_copy(
                session,
                rule,
                resource_kind="operational_rule",
                display_name=rule.name,
                actor_id=actor_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        from datetime import timezone

        rule.archived_at = datetime.now(timezone.utc)
        rule.enabled = False
        session.add(rule)
        record_event(
            session=session,
            event_type="ontology.operational_rule.delete",
            actor=user,
            target_type="operational_rule",
            target_id=str(rule.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "project_id": str(rule.project_id),
                "requested_rule_id": str(rule_id),
                "name": rule.name,
            },
            required=True,
        )
        session.commit()
