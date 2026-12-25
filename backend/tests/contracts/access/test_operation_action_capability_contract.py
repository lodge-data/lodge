"""An operation-run action is gated on the authority it actually exercises.

Approving a run, executing an approved one, and cancelling one are three
different authorities. Under role ranks they could not be told apart -- all three
sat behind a single ``editor`` check, because a rank has no way to say "may
approve but may not execute". As capabilities they are separate, and the two
endpoints that dispatch on an action string gate per action.

This cannot yet be tested end to end: every write-grade capability belongs to the
same built-in roles, so no grantable role holds ``operation.run.approve`` without
also holding ``operation.run.execute``. The distinction only becomes observable
when custom roles are grantable. Until then these tests pin the maps against the
action literals the request schemas accept, so an action cannot be added without
deciding what it requires, and a map entry cannot rot into a capability the
catalog no longer defines.
"""

from __future__ import annotations

import typing

import pytest

from backend.core.authz.capabilities import KNOWN_CAPABILITIES

pytestmark = pytest.mark.contract


def _literal_values(annotation: object) -> set[str]:
    """The values a ``Literal[...]`` annotation permits."""
    assert typing.get_origin(annotation) is typing.Literal, annotation
    return set(typing.get_args(annotation))


def test_every_single_run_action_declares_a_capability() -> None:
    """The four action endpoints route through one helper; each action needs a map entry.

    ``action`` is a ``Literal``, so mypy rejects a route passing an action the map
    does not cover. This test is the other half: it stops the map from carrying an
    action the type no longer has, which would be a capability decision left
    behind for a route that no longer exists.
    """
    from backend.api.ontology.operations_mutate import _ACTION_CAPABILITY, RunAction

    # Derived from the type the routes are declared against, not hardcoded here.
    # Hardcoding would let a fifth action be added, pass this test, and 500 at
    # request time; deriving it means the map and the type cannot disagree.
    assert set(_ACTION_CAPABILITY) == _literal_values(RunAction)
    for action, capability in _ACTION_CAPABILITY.items():
        assert capability in KNOWN_CAPABILITIES, (
            f"action {action!r} requires {capability!r}, which is not in the catalog"
        )

    # Sending a run back for revision is the other half of the approve decision,
    # not a separate authority: both are the reviewer acting on a pending run.
    assert _ACTION_CAPABILITY["request_revision"] == _ACTION_CAPABILITY["approve"]
    # Executing is NOT the same authority as approving. If these ever collapse,
    # the bulk route below stops being meaningfully different from a single gate.
    assert _ACTION_CAPABILITY["execute"] != _ACTION_CAPABILITY["approve"]
    assert _ACTION_CAPABILITY["cancel"] not in {
        _ACTION_CAPABILITY["approve"],
        _ACTION_CAPABILITY["execute"],
    }


def test_the_bulk_action_map_covers_the_schema_and_requires_both_for_approve_execute() -> None:
    """``approve_execute`` does two things, so one capability must not authorize it.

    This is the case a single gate got wrong: a principal granted approval alone
    could apply effects in bulk that the single-run execute endpoint would refuse
    them.
    """
    from backend.api.ontology.operations import _BULK_ACTION_CAPABILITIES
    from backend.api.ontology.operations_mutate import _ACTION_CAPABILITY
    from backend.api.ontology.operations_schemas import OperationRunBulkReviewRequest

    accepted = _literal_values(OperationRunBulkReviewRequest.model_fields["action"].annotation)
    assert set(_BULK_ACTION_CAPABILITIES) == accepted, (
        "every action the bulk request schema accepts needs a capability tuple, or "
        "the route would KeyError on a value that passed validation"
    )

    for action, capabilities in _BULK_ACTION_CAPABILITIES.items():
        assert capabilities, f"bulk action {action!r} declares no capability"
        for capability in capabilities:
            assert capability in KNOWN_CAPABILITIES, (
                f"bulk action {action!r} requires {capability!r}, not in the catalog"
            )

    assert set(_BULK_ACTION_CAPABILITIES["approve_execute"]) == {
        _ACTION_CAPABILITY["approve"],
        _ACTION_CAPABILITY["execute"],
    }, "approve_execute must require exactly what its two single-run equivalents require"
    assert set(_BULK_ACTION_CAPABILITIES["cancel"]) == {_ACTION_CAPABILITY["cancel"]}


def test_the_bulk_route_checks_every_capability_it_declares() -> None:
    """A loop, not a first-match: iterating and gating once per entry is the point.

    Guards the shape rather than the values. If the route were rewritten to gate on
    ``capabilities[0]``, the tuple above would still look right while
    ``approve_execute`` silently required only approval again.
    """
    import ast
    import inspect

    from backend.api.ontology import operations

    source = inspect.getsource(operations.bulk_review_runs)
    tree = ast.parse(source.lstrip())
    loops = [node for node in ast.walk(tree) if isinstance(node, ast.For)]
    gated_in_loop = [
        loop
        for loop in loops
        if any(
            isinstance(inner, ast.Call)
            and getattr(inner.func, "id", None) == "verify_project_capability"
            for inner in ast.walk(loop)
        )
    ]
    assert gated_in_loop, (
        "bulk_review_runs must gate inside a loop over every capability its action "
        "declares; a single call cannot require two capabilities"
    )
