"""Who may decide a pending operation run.

``operation.run.approve`` says a principal may review operation runs in a
project. An operation type can narrow that per type with two policy keys:

``approver_roles``
    Role references (a role definition id or a role key) the decider must hold
    in the run's project, directly, through a group, or tenant-wide. Applies to
    every review decision: approve, reject (cancelling a pending run someone
    else proposed), and request_revision. The proposer withdrawing their own
    run while it is still ``pending_approval`` is not a review decision and is
    not gated: it needs neither a listed role nor ``operation.run.cancel``, only
    ``operation.run.propose`` (``proposer_may_withdraw``). A run an operational
    rule or managed pipeline proposed was not filed by the user it is
    attributed to, so that user cannot withdraw it. An agent's output held for
    review (``pending_output_review``) comes after approval; rejecting it is a
    review decision for everyone, the proposer included.

``allow_self_approval``
    Default ``true``. When ``false`` the user a run was proposed by cannot
    approve it. A run whose provenance verifiably comes from an operational
    rule firing or a managed pipeline run is attributed to a user without that
    user having proposed it, so it is exempt. The ``proposed_by_kind`` label
    alone is not trusted: the REST propose route accepts it from the caller.
    For an agent's output held for review (``pending_output_review``) the user
    who launched the agent (``executed_by``) cannot approve it either, unless
    the launch was that same automation acting under the proposer's name, and
    the proposer can neither approve, reject, nor send back that output.

Administrators get no implicit override. A system administrator or project
owner holds the built-in ``admin`` role for matching, so they may decide only
when the policy lists ``admin`` (by key or id). The recovery path when nobody
listed can act is editing the operation type's policy, which needs
``operation.type.write`` and is itself a governed, attributed change.
"""

from __future__ import annotations

import uuid
from functools import cached_property
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.access.role_definitions import RoleDefinition
from backend.models.knowledge.ontology_operations import (
    REVIEW_PENDING_RUN_STATUSES,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.permissions.tenant_clause import tenant_clause

if TYPE_CHECKING:  # pragma: no cover - annotation only
    from backend.core.authz.resolver import ProjectAuthz
    from backend.models.projects.projects import Project

APPROVER_ROLES_POLICY_KEY = "approver_roles"
ALLOW_SELF_APPROVAL_POLICY_KEY = "allow_self_approval"

# Resolver sources that short-circuit to every capability without naming a role.
_IMPLICIT_ADMIN_SOURCES = frozenset({"system_admin", "owner"})
_BUILTIN_ADMIN_KEY = "admin"


def approver_roles(operation_type: OntologyOperationTypeDefinition) -> list[str]:
    raw = (operation_type.approval_policy or {}).get(APPROVER_ROLES_POLICY_KEY)
    if not isinstance(raw, list):
        return []
    return [str(ref) for ref in raw if isinstance(ref, str) and ref]


def allow_self_approval(operation_type: OntologyOperationTypeDefinition) -> bool:
    return (operation_type.approval_policy or {}).get(ALLOW_SELF_APPROVAL_POLICY_KEY) is not False


class RunApprover:
    """The principal deciding a run, with its roles in the project resolved lazily.

    Construction is free; the role lookup runs only when a policy asks for it,
    so listing runs whose types declare no approver roles costs no queries.
    """

    def __init__(
        self,
        session: Session,
        *,
        authz: "ProjectAuthz",
        tenant_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        include_tenant_roles: bool,
    ) -> None:
        self._session = session
        self._authz = authz
        self._tenant_id = tenant_id
        self.user_id = user_id
        self._include_tenant_roles = include_tenant_roles

    @property
    def source(self) -> str:
        return self._authz.source

    @property
    def implicit_admin(self) -> bool:
        return self.source in _IMPLICIT_ADMIN_SOURCES

    @cached_property
    def roles(self) -> list[RoleDefinition]:
        """Every role the principal holds in the project."""
        from backend.modules.permissions import (
            group_role_ids_for_user_on_project,
            member_row,
        )
        from backend.modules.permissions.tenant_roles import tenant_roles_for_user

        if self.user_id is None:
            return []
        project_id = self._authz.project_id
        if self.implicit_admin:
            # The resolver short-circuits these before reading grants, so its
            # role ids are empty; read the grants the principal really holds.
            row = member_row(self._session, project_id=project_id, user_id=self.user_id)
            held_ids = set(
                group_role_ids_for_user_on_project(
                    self._session, project_id=project_id, user_id=self.user_id
                )
            )
            if row is not None:
                held_ids.add(row.role_id)
        else:
            held_ids = set(self._authz.role_ids)
        clauses: list[Any] = []
        if held_ids:
            clauses.append(col(RoleDefinition.id).in_(held_ids))
        if self.implicit_admin:
            clauses.append(
                col(RoleDefinition.builtin).is_(True)
                & (col(RoleDefinition.key) == _BUILTIN_ADMIN_KEY)
                & tenant_clause(RoleDefinition.tenant_id, self._tenant_id)
            )
        rows: dict[uuid.UUID, RoleDefinition] = {}
        if clauses:
            for role in self._session.scalars(select(RoleDefinition).where(or_(*clauses))):
                rows[role.id] = role
        if self._include_tenant_roles:
            for role in tenant_roles_for_user(
                self._session, tenant_id=self._tenant_id, user_id=self.user_id
            ):
                rows[role.id] = role
        return list(rows.values())

    def match(self, refs: list[str]) -> str | None:
        """The first listed reference the principal holds, or ``None``."""
        held_ids = {str(role.id) for role in self.roles}
        held_keys = {role.key for role in self.roles}
        if self.implicit_admin:
            held_keys.add(_BUILTIN_ADMIN_KEY)
        for ref in refs:
            if ref in held_keys or _normalized_uuid(ref) in held_ids:
                return ref
        return None


def run_approver(
    session: Session,
    authz: "ProjectAuthz",
    user_or_id: Any,
) -> RunApprover:
    """Build the approver for a resolved caller (an ``AuthUser`` or a user id).

    Tenant-wide roles count exactly when the resolver counted tenant
    capabilities: not for a project-scoped API key, which is the narrower grant.
    """
    from backend.core.auth.base import AuthUser
    from backend.models.projects.projects import Project

    include_tenant_roles = True
    raw_id: Any = user_or_id
    if isinstance(user_or_id, AuthUser):
        raw_id = user_or_id.user_id
        include_tenant_roles = user_or_id.principal_kind == "user" and (
            user_or_id.granted_project_ids is None or user_or_id.delegated_project_authority
        )
    try:
        user_id: uuid.UUID | None = uuid.UUID(str(raw_id))
    except (TypeError, ValueError):
        user_id = None
    project = session.get(Project, authz.project_id)
    return RunApprover(
        session,
        authz=authz,
        tenant_id=project.tenant_id if project is not None else None,
        user_id=user_id,
        include_tenant_roles=include_tenant_roles,
    )


def check_run_decision(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    approver: RunApprover | None,
    decision: str,
    name_roles: bool = True,
    automation_proposed_run_ids: set[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Refuse a decision the operation type's approver policy does not allow.

    ``decision`` is ``approve``, ``reject``, or ``request_revision``. Returns the
    audit fields to record on the decision's event; empty when the policy
    declares neither key, so existing event payloads are unchanged. A caller
    that cannot identify the decider (``approver is None``) is refused whenever
    the policy declares either key. ``name_roles=False`` skips resolving role
    names for the refusal message, for callers that only need the verdict.
    """
    refs = approver_roles(operation_type)
    self_allowed = allow_self_approval(operation_type)
    if not refs and self_allowed:
        return {}
    if approver is None:
        raise OperationPolicyError("this operation's approver policy needs an identified approver")
    is_proposer = run.proposed_by is not None and approver.user_id == run.proposed_by
    audit: dict[str, Any] = {}
    if decision == "reject" and is_proposer and run.status == "pending_approval":
        # Withdrawing one's own proposal, not a review decision.
        return audit
    if decision != "approve" and not self_allowed and run.status == "pending_output_review":
        # Held output is decided after approval; its proposer is conflicted
        # whichever way they decide it.
        if is_proposer and not _automation_proposed(
            session, run, preloaded_rule_run_ids=automation_proposed_run_ids
        ):
            raise OperationPolicyError(
                "this operation does not allow self-approval: the user who proposed "
                "the run cannot decide its agent's output"
            )
        audit[ALLOW_SELF_APPROVAL_POLICY_KEY] = False
    if decision == "approve" and not self_allowed:
        automated = None
        if is_proposer:
            automated = _automation_proposed(
                session, run, preloaded_rule_run_ids=automation_proposed_run_ids
            )
            if not automated:
                raise OperationPolicyError(
                    "this operation does not allow self-approval: the user who proposed "
                    "the run cannot approve it"
                )
        if _is_output_launcher(
            session,
            run,
            approver,
            automated=automated,
            preloaded_rule_run_ids=automation_proposed_run_ids,
        ):
            raise OperationPolicyError(
                "this operation does not allow self-approval: the user who launched "
                "the agent cannot approve its output"
            )
        audit[ALLOW_SELF_APPROVAL_POLICY_KEY] = False
    if refs:
        matched = approver.match(refs)
        if matched is None:
            allowed = _role_names(session, operation_type, refs) if name_roles else ", ".join(refs)
            raise OperationPolicyError(
                f"only these roles may {_verb(decision)} runs of this operation: {allowed}"
            )
        audit[APPROVER_ROLES_POLICY_KEY] = refs
        audit["matched_role"] = matched
        if approver.implicit_admin:
            # System administrator or project owner, matched as the built-in admin.
            audit["approver_source"] = approver.source
    return audit


def proposer_may_withdraw(
    session: Session,
    run: OntologyOperationRun,
    *,
    user_id: uuid.UUID | None,
    capabilities: frozenset[str],
) -> bool:
    """Whether the caller may cancel this run as its proposer withdrawing it.

    The authority that lets a proposer cancel their own run without
    ``operation.run.cancel``: the run still awaits approval, the caller is the
    user who filed it (for an agent-filed run, the user the agent acted for),
    and the caller may still propose. A run automation proposed under the
    caller's name was not filed by them. Held agent output
    (``pending_output_review``) is excluded: rejecting it is a review decision.
    ``cancel_operation_run`` calls this again under the row lock. The rule
    firing lookup runs in the run's recorded branch, where the firing was
    recorded.
    """
    from backend.modules.ontology.operations.run_scope import in_recorded_scope

    return (
        run.status == "pending_approval"
        and run.proposed_by is not None
        and user_id == run.proposed_by
        and "operation.run.propose" in capabilities
        and not in_recorded_scope(run, lambda: _automation_proposed(session, run), session=session)
    )


def can_approve(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    approver: RunApprover,
    capabilities: frozenset[str],
    automation_proposed_run_ids: set[uuid.UUID] | None = None,
) -> bool:
    """Whether the caller could approve this run now, for UIs to hide the button."""
    if run.status not in REVIEW_PENDING_RUN_STATUSES or "operation.run.approve" not in capabilities:
        return False
    try:
        check_run_decision(
            session,
            operation_type=operation_type,
            run=run,
            approver=approver,
            decision="approve",
            name_roles=False,
            automation_proposed_run_ids=automation_proposed_run_ids,
        )
    except OperationPolicyError:
        return False
    return True


def validate_approver_policy(
    session: Session,
    *,
    project: "Project",
    policy: dict[str, Any],
) -> None:
    """Shape-check both keys and require every role reference to exist."""
    self_approval = policy.get(ALLOW_SELF_APPROVAL_POLICY_KEY)
    if self_approval is not None and not isinstance(self_approval, bool):
        raise OperationValidationError("approval_policy.allow_self_approval must be a boolean")
    raw = policy.get(APPROVER_ROLES_POLICY_KEY)
    if raw is None:
        return
    if not isinstance(raw, list) or not raw:
        raise OperationValidationError(
            "approval_policy.approver_roles must be a non-empty list; omit it to let "
            "anyone with operation.run.approve decide"
        )
    if any(not isinstance(ref, str) or not ref.strip() for ref in raw):
        raise OperationValidationError(
            "approval_policy.approver_roles entries must be role ids or role keys"
        )
    known = _roles_for_refs(session, project=project, refs=raw)
    unknown = [ref for ref in raw if ref not in known]
    if unknown:
        raise OperationValidationError(
            "approval_policy.approver_roles names roles that do not exist in this "
            f"project: {', '.join(unknown)}"
        )


def _roles_for_refs(
    session: Session,
    *,
    project: "Project",
    refs: list[str],
) -> dict[str, RoleDefinition]:
    """Resolve references to roles available in the project (tenant-wide or its own)."""
    ids = {parsed for ref in refs if (parsed := _normalized_uuid(ref))}
    keys = {ref for ref in refs if not _normalized_uuid(ref)}
    if not ids and not keys:
        return {}
    match: list[Any] = []
    if ids:
        match.append(col(RoleDefinition.id).in_([uuid.UUID(value) for value in ids]))
    if keys:
        match.append(col(RoleDefinition.key).in_(keys))
    rows = session.scalars(
        select(RoleDefinition).where(
            tenant_clause(RoleDefinition.tenant_id, project.tenant_id),
            or_(
                col(RoleDefinition.project_id).is_(None),
                col(RoleDefinition.project_id) == project.id,
            ),
            or_(*match),
        )
    ).all()
    resolved: dict[str, RoleDefinition] = {}
    for ref in refs:
        for row in rows:
            if str(row.id) == _normalized_uuid(ref) or row.key == ref:
                # A project role shadows a tenant-wide one of the same key.
                if ref not in resolved or row.project_id is not None:
                    resolved[ref] = row
    return resolved


def _role_names(
    session: Session, operation_type: OntologyOperationTypeDefinition, refs: list[str]
) -> str:
    from backend.models.projects.projects import Project

    project = session.get(Project, operation_type.project_id)
    known = _roles_for_refs(session, project=project, refs=refs) if project is not None else {}
    return ", ".join(known[ref].name if ref in known else ref for ref in refs)


def _verb(decision: str) -> str:
    return {"reject": "reject", "request_revision": "request revision of"}.get(decision, "approve")


def _is_output_launcher(
    session: Session,
    run: OntologyOperationRun,
    approver: RunApprover,
    *,
    automated: bool | None,
    preloaded_rule_run_ids: set[uuid.UUID] | None = None,
) -> bool:
    """Whether the approver launched the agent whose held output is being decided.

    An operational rule executes the run it proposed under the proposer's name,
    so a launch by the proposer of an automation-proposed run was not theirs.
    """
    if run.status != "pending_output_review" or run.executed_by is None:
        return False
    if approver.user_id != run.executed_by:
        return False
    if run.executed_by != run.proposed_by:
        return True
    return not (
        automated
        if automated is not None
        else _automation_proposed(
            session, run, preloaded_rule_run_ids=preloaded_rule_run_ids
        )
    )


def _automation_proposed(
    session: Session,
    run: OntologyOperationRun,
    *,
    preloaded_rule_run_ids: set[uuid.UUID] | None = None,
) -> bool:
    """Whether server-side automation, not the attributed user, proposed the run."""
    if run.proposed_by_kind == "managed_pipeline" and run.managed_pipeline_run_id is not None:
        return True
    if run.proposed_by_kind != "operational_rule":
        return False
    if preloaded_rule_run_ids is not None:
        return run.id in preloaded_rule_run_ids
    from backend.models.knowledge.operational_rules import OperationalRuleFiring

    # Decisions run inside the run's recorded branch scope, where the firing
    # that created the run was recorded too, so the branch-scoped read finds it.
    firing = session.exec(
        select(OperationalRuleFiring.id)
        .where(
            col(OperationalRuleFiring.operation_run_id) == run.id,
            col(OperationalRuleFiring.project_id) == run.project_id,
        )
        .limit(1)
    ).first()
    return firing is not None


def _normalized_uuid(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError):
        return None


__all__ = [
    "ALLOW_SELF_APPROVAL_POLICY_KEY",
    "APPROVER_ROLES_POLICY_KEY",
    "RunApprover",
    "allow_self_approval",
    "approver_roles",
    "can_approve",
    "check_run_decision",
    "proposer_may_withdraw",
    "run_approver",
    "validate_approver_policy",
]
