"""Whether a person decided what an operation run writes, and when.

The run's own columns do not answer this. ``proposed_by_kind`` is a label the
REST route accepts from its caller, and ``proposed_by``, ``approved_by`` and
``executed_by`` name the user an agent, a rule or a pipeline acts for as
readily as the user themself. So the routes a signed-in person's request
reaches record the decision here, on ``run.policy_decision``, which no caller
can write. A run with no record is an automation's.

Proposing, approving and executing each count: all three put the run's values
in front of a person who chose to go ahead. The latest is the decision.
Values an agent or a function worked out during the run were not in front of
that person, so they stay an automation's until a person approves them.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from backend.core.auth.base import AuthUser
from backend.models.base import utcnow
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.entity_profiles.hand_edits import PersonDecision
from backend.modules.ontology.property_writes.action_writes import is_dated_binding

_KEY = "person_decision"
#: ``run.result`` key naming the parameters a function computed during the run.
COMPUTED_PARAMETERS_KEY = "computed_parameter_names"


def acts_in_person(user: AuthUser) -> bool:
    """A signed-in person's own session, in Lodge or in an app. An API key is a program."""
    return user.principal_kind == "user" and user.api_key_id is None and user.granted_scopes is None


def record_person_decision(
    run: OntologyOperationRun, person_id: uuid.UUID | None, *, reviewed_output: bool = False
) -> None:
    if person_id is None:
        return
    run.policy_decision = {
        **dict(run.policy_decision or {}),
        _KEY: {
            "person_id": str(person_id),
            "at": utcnow().isoformat(),
            "reviewed_output": reviewed_output,
        },
    }


def clear_person_decision(run: OntologyOperationRun) -> None:
    """Forget the decision: something other than a person changed the values since."""
    run.policy_decision = {
        key: value for key, value in dict(run.policy_decision or {}).items() if key != _KEY
    }


def person_decisions(
    run: OntologyOperationRun, bindings: Mapping[str, Any], *, refs: Iterable[Any] = ()
) -> dict[str, PersonDecision]:
    """The decision behind each property of ``bindings`` (property -> effect binding).

    ``refs`` are the effect's entity refs: a person who did not see which
    record a run would pick did not decide that record's values.
    """
    recorded = (run.policy_decision or {}).get(_KEY)
    if not isinstance(recorded, dict):
        return {}
    decision = PersonDecision(
        person_id=uuid.UUID(recorded["person_id"]), at=datetime.fromisoformat(recorded["at"])
    )
    computed = _computed_parameters(run) if not recorded["reviewed_output"] else frozenset()
    if any(_ref_parameter(ref) in computed for ref in refs):
        return {}
    return {
        str(name): decision
        for name, binding in bindings.items()
        if computed.isdisjoint(_parameters_of(binding))
    }


def _computed_parameters(run: OntologyOperationRun) -> frozenset[str]:
    # agent_result reads the related-entity effect, which reads this module.
    from backend.modules.ontology.operations.agent_result import REPORTED_PARAMETERS_KEY

    result = run.result or {}
    return frozenset(
        str(name)
        for key in (REPORTED_PARAMETERS_KEY, COMPUTED_PARAMETERS_KEY)
        for name in result.get(key) or []
    )


def _ref_parameter(ref: Any) -> str | None:
    prefix, _, name = str(ref or "").partition(":")
    return name if prefix in {"param", "param_all"} else None


def _parameters_of(binding: Any) -> Iterable[str]:
    if is_dated_binding(binding):
        return _parameters_of(binding["value"])
    if isinstance(binding, dict) and "value" not in binding and "parameter" in binding:
        return [str(binding["parameter"])]
    return []


__all__ = [
    "COMPUTED_PARAMETERS_KEY",
    "acts_in_person",
    "clear_person_decision",
    "person_decisions",
    "record_person_decision",
]
