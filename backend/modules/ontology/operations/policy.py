"""Policy evaluation for ontology operation runs."""

from __future__ import annotations

from typing import Any

from backend.core.authz.builtin_roles import strongest_builtin_role_within
from backend.core.authz.capabilities import CAPABILITY_CATALOG
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.members import PROJECT_ROLES
from backend.modules.ontology.operations.errors import OperationPolicyError

AUTO_EXECUTE_POLICY_KEY = "allow_auto_execute"
REQUIRED_ROLE_POLICY_KEY = "required_role"
REQUIRES_APPROVAL_POLICY_KEY = "requires_approval"
BLOCKED_TARGET_PROPERTIES_POLICY_KEY = "blocked_target_properties"
REQUIRED_TARGET_PROPERTIES_POLICY_KEY = "required_target_properties"
REVIEW_DECISIONS_POLICY_KEY = "review_decisions"
REVISION_STATE_POLICY_KEY = "revision_state"

# The decisions a reviewer of a pending run may take. ``approve`` and
# ``reject`` are always available; ``request_revision`` is opt-in and requires
# the target type to declare a state the run can send the object back to.
DECISION_APPROVE = "approve"
DECISION_REJECT = "reject"
DECISION_REQUEST_REVISION = "request_revision"
ALLOWED_REVIEW_DECISIONS = (DECISION_APPROVE, DECISION_REJECT, DECISION_REQUEST_REVISION)
DEFAULT_REVIEW_DECISIONS = (DECISION_APPROVE, DECISION_REJECT)
# The default state ``request_revision`` moves the target to when the
# operation type does not name one explicitly, used only when the target type
# actually declares it.
DEFAULT_REVISION_STATE = "needs_revision"


def review_decisions(operation_type: OntologyOperationTypeDefinition) -> list[str]:
    """The reviewer decisions this operation declares, defaulting to
    approve/reject. Deduped, order preserved. Never returns an empty list."""
    raw = (operation_type.approval_policy or {}).get(REVIEW_DECISIONS_POLICY_KEY)
    if not isinstance(raw, list):
        return list(DEFAULT_REVIEW_DECISIONS)
    seen: list[str] = []
    for value in raw:
        if isinstance(value, str) and value in ALLOWED_REVIEW_DECISIONS and value not in seen:
            seen.append(value)
    return seen or list(DEFAULT_REVIEW_DECISIONS)


def declared_revision_state_from_policy(policy: dict[str, Any]) -> str:
    """The state ``request_revision`` targets given a raw approval policy: the
    declared ``revision_state`` or the default ``needs_revision``. Existence on
    the target type is validated at definition time and re-checked at
    transition time."""
    raw = (policy or {}).get(REVISION_STATE_POLICY_KEY)
    if isinstance(raw, str) and raw:
        return raw
    return DEFAULT_REVISION_STATE


def declared_revision_state(operation_type: OntologyOperationTypeDefinition) -> str:
    """The state ``request_revision`` targets for an operation type."""
    return declared_revision_state_from_policy(operation_type.approval_policy or {})


def requires_approval(operation_type: OntologyOperationTypeDefinition) -> bool:
    """Whether a run of this operation waits for a reviewer. Approval is
    required unless the type explicitly opts out."""
    return bool((operation_type.approval_policy or {}).get(REQUIRES_APPROVAL_POLICY_KEY, True))


def policy_decision(
    operation_type: OntologyOperationTypeDefinition,
    *,
    caller_capabilities: frozenset[str] | None,
    object_state: str | None,
    target_properties: dict[str, Any],
    execution_requested: bool,
) -> dict[str, Any]:
    assert_role_allowed(operation_type, caller_capabilities)
    allowed_states = list(operation_type.allowed_source_states or [])
    if allowed_states and object_state not in allowed_states:
        raise OperationPolicyError(
            f"operation requires object state in {allowed_states}, got {object_state!r}"
        )
    policy = dict(operation_type.approval_policy or {})
    blocked_properties = _string_list(policy.get(BLOCKED_TARGET_PROPERTIES_POLICY_KEY))
    blocked_hits = [key for key in blocked_properties if bool((target_properties or {}).get(key))]
    if blocked_hits:
        raise OperationPolicyError(
            f"operation blocked by target properties: {', '.join(sorted(blocked_hits))}"
        )
    required_properties = _string_list(policy.get(REQUIRED_TARGET_PROPERTIES_POLICY_KEY))
    missing_required = [
        key for key in required_properties if not bool((target_properties or {}).get(key))
    ]
    if missing_required:
        raise OperationPolicyError(
            "operation requires target properties: " + ", ".join(sorted(missing_required))
        )
    approval_required = requires_approval(operation_type)
    auto_execute_allowed = (
        bool(policy.get(AUTO_EXECUTE_POLICY_KEY, False)) and not approval_required
    )
    return {
        "allowed": True,
        # This dict is persisted verbatim onto ``OntologyOperationRun`` and
        # re-emitted as the ``validated`` event, so ``caller_role`` is a wire key
        # with stored history behind it and stays. Note it must be a role NAME and
        # not the capability set: a frozenset does not survive JSON serialization,
        # so assigning the set here is a persist-path failure, not a naming choice.
        #
        # The caller's capability SET is deliberately NOT here. Every read path for
        # this dict is gated at viewer -- the run list and detail routes return it
        # verbatim, the run-events route returns the payload, and the agent tool
        # copies it into model context -- so publishing the set would tell the
        # lowest-privileged member of a project exactly what authority each of
        # their colleagues holds, plus the internal capability vocabulary to name
        # it with. Derivable from the role name today, an enumeration surface the
        # moment custom roles are grantable. It belongs in the audit record, which
        # is separately authorized and where ``PolicyDecision.to_audit`` already
        # puts it.
        "caller_role": strongest_builtin_role_within(caller_capabilities or frozenset()),
        "required_role": required_role(operation_type),
        "object_state": object_state,
        "blocked_target_properties": blocked_properties,
        "required_target_properties": required_properties,
        "requires_approval": approval_required,
        "auto_execute_allowed": auto_execute_allowed,
        "execution_requested": execution_requested,
    }


# The grades that satisfy an operation type's authored ``required_role``. A role
# name on an operation type is read as a GRADE of operation authority, not as
# "holds every capability of that built-in role": the latter refuses a
# tenant-authored role that holds ``operation.run.propose`` and
# ``operation.run.execute`` but, say, no raw-content read, which is exactly the
# field role operations exist for.
_GRADES_MEETING_ROLE: dict[str, frozenset[str]] = {
    "viewer": frozenset({"read", "write", "govern"}),
    "editor": frozenset({"write", "govern"}),
    "admin": frozenset({"govern"}),
}
_OPERATION_CAPABILITIES_BY_GRADE: dict[str, frozenset[str]] = {
    grade: frozenset(
        spec.name
        for spec in CAPABILITY_CATALOG
        if spec.domain == "operation" and spec.grade == grade and spec.scope == "project"
    )
    for grade in ("read", "write", "govern")
}


def assert_rule_execution_allowed(caller_capabilities: frozenset[str] | None) -> None:
    if "operation.run.execute" not in (caller_capabilities or frozenset()):
        raise OperationPolicyError("operation execution requires operation.run.execute")


def assert_role_allowed(
    operation_type: OntologyOperationTypeDefinition,
    caller_capabilities: frozenset[str] | None,
) -> None:
    """Assert the caller may act on runs of this operation type.

    An operation type authors its requirement as a role name
    (``approval_policy.required_role``). It is met when the caller holds at least
    one operation capability of that role's grade or higher: any operation
    capability for ``viewer``, a run capability such as
    ``operation.run.propose`` for ``editor``, and ``operation.type.write`` or
    ``operation.rule.write`` for ``admin``.

    For the built-in roles this is the same answer the subset test gave, because
    each built-in holds every operation capability of its grades and none above
    them. The action itself (propose, approve, execute, cancel) is gated by its
    own capability at the route, so this check only adds the operation type's
    minimum grade.
    """
    required = required_role(operation_type)
    # ``required_role`` coerces anything it does not recognize to "admin", so this
    # lookup cannot miss today. It still fails closed rather than subscripting, so
    # an authorization check can never become a 500.
    grades = _GRADES_MEETING_ROLE.get(required)
    if grades is None:
        raise OperationPolicyError(f"operation declares unknown required role {required!r}")
    held = caller_capabilities or frozenset()
    if not any(held & _OPERATION_CAPABILITIES_BY_GRADE[grade] for grade in grades):
        raise OperationPolicyError(f"operation requires {required} role")


def required_role(operation_type: OntologyOperationTypeDefinition) -> str:
    raw = (operation_type.approval_policy or {}).get(REQUIRED_ROLE_POLICY_KEY) or "editor"
    role = str(raw)
    if role not in PROJECT_ROLES:
        return "admin"
    return role


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item]
