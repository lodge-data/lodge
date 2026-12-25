"""The Ontology Studio control tool's capabilities must preserve its two tiers.

``_require_write_access`` used to take a ROLE -- ``"admin"`` or ``"viewer"``, the
only two values any of its forty-four call sites ever passed. It takes a capability
now, and nothing else proves the swap preserved who reaches what:
``route_population_baseline.txt`` covers HTTP routes, and this is an agent tool.

Grade is what decides the population for a built-in role, so the invariant is
that ordinary Studio actions keep the original govern and read tiers. Model
publication actions also check the corresponding model permission while retaining
the Studio tier, so adding this action family does not widen Studio access.
"""

from __future__ import annotations

import ast
import pathlib

from backend.core.authz.capabilities import CAPABILITY_SPECS, KNOWN_CAPABILITIES

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
_STUDIO = _REPO_ROOT / "backend/core/agent/ontology_workspace"

# The two tiers the role ladder had, named. Changing either is a population
# change on the agent surface and must be a deliberate, reviewed decision.
ADMIN_TIER = "ontology.workspace.administer"
MEMBER_TIER = "ontology.workspace.read"


def _capability_literals() -> dict[str, list[str]]:
    """Every `required_capability=` literal in the Studio package, by file."""
    found: dict[str, list[str]] = {}
    for path in sorted(_STUDIO.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        names: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg == "required_capability" and isinstance(kw.value, ast.Constant):
                    names.append(kw.value.value)
        if names:
            found[str(path.relative_to(_REPO_ROOT))] = names
    return found


def test_the_studio_asks_only_for_its_two_tiers() -> None:
    by_file = _capability_literals()
    model_actions = "backend/core/agent/ontology_workspace/platform_model_actions.py"
    model_capabilities = by_file.pop(model_actions)
    assert set(model_capabilities) == {ADMIN_TIER, MEMBER_TIER, "model.read", "model.write"}
    seen = {name for names in by_file.values() for name in names}
    assert seen, "found no required_capability literals; the walk is wrong"
    unexpected = sorted(seen - {ADMIN_TIER, MEMBER_TIER})
    assert not unexpected, f"Unexpected Ontology Studio capability: {unexpected}"


def test_model_actions_preserve_studio_tiers_and_add_model_authority() -> None:
    path = _STUDIO / "platform_model_actions.py"
    tree = ast.parse(path.read_text())
    expected = {
        "list_platform_models": [MEMBER_TIER, "model.read"],
        "bind_platform_model": [ADMIN_TIER, "model.write"],
    }
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in expected:
            actual = [
                keyword.value.value
                for call in ast.walk(node)
                if isinstance(call, ast.Call)
                for keyword in call.keywords
                if keyword.arg == "required_capability" and isinstance(keyword.value, ast.Constant)
            ]
            assert actual == expected.pop(node.name)
    assert not expected


def test_both_tiers_are_real_and_carry_the_grade_that_preserves_the_population() -> None:
    for name, grade, was in ((ADMIN_TIER, "govern", "admin"), (MEMBER_TIER, "read", "viewer")):
        assert name in KNOWN_CAPABILITIES, f"{name} is not in the catalog"
        actual = CAPABILITY_SPECS[name].grade
        assert actual == grade, (
            f"{name} stands in for the Studio's {was!r} tier and must be {grade} "
            f"grade, but is {actual!r}. Among the built-in roles, only that grade "
            f"admits the same people the {was!r} role check admitted; a write-grade "
            "capability here would hand the admin tier to every project editor."
        )


def test_no_role_string_gates_the_studio_any_more() -> None:
    """The ladder is gone; a resurrected one would not fail anything else here."""
    offenders: list[str] = []
    for path in sorted(_STUDIO.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            # required_role= as a keyword anywhere in the package
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "required_role":
                        offenders.append(f"{path.relative_to(_REPO_ROOT)}:{node.lineno}")
            # a bare ROLE_RANK subscript
            if isinstance(node, ast.Subscript) and getattr(node.value, "id", None) == "ROLE_RANK":
                offenders.append(f"{path.relative_to(_REPO_ROOT)}:{node.lineno}")
    assert not offenders, f"role-string gating is back in the Studio tool: {offenders}"
