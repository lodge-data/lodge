"""Contract scanners retain action gates and reject writes in retired handlers."""

from __future__ import annotations

import ast

import pytest

from backend.tests.contracts.access import test_mutations_are_not_read_gated as mutations
from backend.tests.contracts.access import test_route_population_lock_contract as populations

_RETIREMENT = """\
async def retired(body, user):
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "project.read")
    raise HTTPException(status_code=410, detail="Retired")
"""


def _function(source: str):
    return ast.parse(source).body[0]


@pytest.mark.parametrize("resolver", ["resolve_project_authz", "verify_project_capability"])
def test_canonical_authz_keeps_a_computed_action_unknown(resolver):
    node = _function(
        f"""\
def action(session, project, user, capability):
    authz = {resolver}(session, project, user)
    if authz.can(capability):
        return True
"""
    )
    assert populations._resolved_authz_admits(node) == frozenset({populations.UNKNOWN})


def test_canonical_authz_keeps_a_literal_action_gate():
    node = _function(
        """\
def action(session, project, user):
    authz = verify_project_capability(session, project, user, "project.read")
    if authz.can("operation.run.execute"):
        return True
"""
    )
    assert populations._resolved_authz_admits(node) == populations._admits(
        "verify_project_capability", "operation.run.execute"
    )


def test_omitting_the_actual_dynamic_action_guard_changes_population():
    source = (populations.REPO_ROOT / "backend/api/ontology/operations_mutate.py").read_text()
    node = next(
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name == "_authorize_run_action"
    )
    assert populations._resolved_authz_admits(node) == frozenset({populations.UNKNOWN})
    guard = next(
        item
        for item in ast.walk(node)
        if isinstance(item, ast.If) and ast.unparse(item.test) == "authz.can(required_capability)"
    )
    guard.test = ast.Constant(False)
    assert populations._resolved_authz_admits(node) == frozenset(populations.STORED_ROLES)


def test_unconditional_capability_only_retirement_is_read_only():
    assert mutations._is_read_only_retirement(_function(_RETIREMENT))


def test_canonical_authenticated_retirement_metadata_is_read_only():
    source = '@router.post("", response_model=Read, deprecated=True)\n' + _RETIREMENT.replace(
        "user):", "user: AuthUser = Depends(get_current_user)):"
    )
    assert mutations._is_read_only_retirement(_function(source))


@pytest.mark.parametrize(
    "metadata",
    [
        "@router.post('', dependencies=[Depends(save_changes)])\n",
        "@router.post('', dependencies=saved_dependencies)\n",
        "@router.post('', response_model=save_changes())\n",
        "@wrapper\n",
        "@wrapper()\n@router.post('')\n",
    ],
)
def test_retirement_cannot_hide_route_dependencies_or_wrappers(metadata):
    assert not mutations._is_read_only_retirement(_function(metadata + _RETIREMENT))


@pytest.mark.parametrize(
    "declaration",
    [
        "user=Depends(save_changes)",
        "user=save_changes()",
        "user=Depends(get_current_user())",
        "user=Depends(get_current_user, use_cache=save_changes())",
        "user: Annotated[AuthUser, Depends(save_changes)]",
    ],
)
def test_retirement_cannot_hide_parameter_dependencies_or_default_calls(declaration):
    source = _RETIREMENT.replace("user):", declaration + "):")
    assert not mutations._is_read_only_retirement(_function(source))


@pytest.mark.parametrize(
    "old,new",
    [
        ("    with get_session()", "    save_changes()\n    with get_session()"),
        ("    raise HTTPException", "    session.commit()\n    raise HTTPException"),
        (
            "        verify_project_capability",
            "        session.commit()\n        verify_project_capability",
        ),
        ("get_session()", "get_session(save_changes())"),
        ("get_session() as session:", "get_session() as session, save_changes():"),
        ("body.project_id", "save_changes()"),
        ('detail="Retired"', "detail=save_changes()"),
        ('detail="Retired")', 'detail="Retired") from save_changes()'),
        ("status_code=410", "status_code=403"),
        ("status_code=410", "status_code=410.0"),
        ("    raise HTTPException", "    if body.disabled:\n        raise HTTPException"),
    ],
)
def test_retirement_recognition_cannot_hide_other_work(old, new):
    assert old in _RETIREMENT
    assert not mutations._is_read_only_retirement(_function(_RETIREMENT.replace(old, new)))


def test_a_write_in_the_actual_retired_route_is_not_exempt():
    source = (mutations._REPO_ROOT / "backend/api/workspaces/ontology.py").read_text()
    node = next(
        node
        for node in ast.parse(source).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "create_ontology_workspace"
    )
    assert mutations._is_read_only_retirement(node)
    node.body[0].body.insert(0, ast.parse("session.commit()").body[0])
    assert not mutations._is_read_only_retirement(node)
