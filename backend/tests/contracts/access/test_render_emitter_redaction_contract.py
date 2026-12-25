"""Each profile payload carries filtered properties and the matching withheld set.

Canonical entity/relationship renders already include property admission. Profile
snapshots need their own boundary because summaries and claim groups quote the
snapshot values. These checks follow the actual argument at each serialization
site; an unrelated filter in the same function cannot authorize another payload.
"""

from __future__ import annotations

import ast

import pytest

from backend.tests.contracts.access.test_marking_property_redaction_contract import (
    _BACKEND,
    _REPO_ROOT,
    _function,
    _name,
    _parents,
    _production_python_files,
)

pytestmark = pytest.mark.contract
_SERIALIZER = "entity_profile_to_public_dict"
_VISIBILITY = "backend.modules.ontology.entity_profiles.visibility"
_FORWARDERS = {
    "backend/modules/ontology/entity_profiles/presentation.py",
    "backend/modules/ontology/entity_profiles/serialization.py",
}


def _binding(function: ast.AST, name: str, before: int) -> ast.AST | None:
    bindings = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        and node.lineno < before
        and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)
    ]
    return max(bindings, key=lambda node: node.lineno).value if bindings else None


def _filtered_profile_call(call: ast.Call, function: ast.AST, tree: ast.AST, relative: str) -> bool:
    keywords = {keyword.arg: keyword.value for keyword in call.keywords}
    properties = keywords.get("properties")
    withheld = keywords.get("withheld")
    if properties is None or withheld is None:
        return False
    if isinstance(properties, ast.Name):
        source = _binding(function, properties.id, call.lineno)
        visibility_names = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == _VISIBILITY
            for alias in node.names
            if alias.name == "visible_profile_properties"
        }
        visibility_names -= {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        if isinstance(source, ast.Call) and _name(source) in visibility_names:
            candidates = {keyword.arg: keyword.value for keyword in source.keywords}
            candidate = candidates.get("profile_properties")
            original = (
                withheld.left.args[0]
                if (
                    isinstance(withheld, ast.BinOp)
                    and isinstance(withheld.left, ast.Call)
                    and withheld.left.args
                )
                else None
            )
            if isinstance(original, ast.BoolOp) and isinstance(original.op, ast.Or):
                original = original.values[0]
            return (
                candidate is not None
                and original is not None
                and ast.unparse(candidate) == ast.unparse(original)
                and isinstance(withheld, ast.BinOp)
                and isinstance(withheld.op, ast.Sub)
                and (
                    ast.unparse(withheld.right) == f"frozenset({properties.id})"
                    and isinstance(withheld.left, ast.Call)
                    and _name(withheld.left) == "frozenset"
                )
            )
        # The agent tool's filter is computed from its exact operation refusal set.
        if relative == "backend/core/ontology/registry/resolution_tools.py" and (
            isinstance(source, ast.DictComp) and ast.unparse(withheld) == "refused"
        ):
            refusals = _binding(function, "refused", source.lineno)
            return (
                isinstance(refusals, ast.Call)
                and _name(refusals) == "_agent_refusals"
                and any(
                    ast.unparse(condition) == "name not in refused"
                    for generator in source.generators
                    for condition in generator.ifs
                )
            )
    # Network entity details serialize the exact admitted live values, including
    # a readable protected value absent from the derived profile snapshot.
    if relative == "backend/api/network/entities.py" and (
        ast.unparse(properties) == "response['properties']" and ast.unparse(withheld) == "withheld"
    ):
        return any(
            isinstance(node, ast.Assign)
            and node.lineno < call.lineno
            and len(node.targets) == 1
            and ast.unparse(node.targets[0]) == "(response, withheld)"
            and isinstance(node.value, ast.Call)
            and _name(node.value) == "entity_display"
            for node in ast.walk(function)
        )
    return False


def _unfiltered_profile_sites(tree: ast.AST, relative: str) -> list[int]:
    parents = _parents(tree)
    return [
        call.lineno
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and _name(call) == _SERIALIZER
        and (function := _function(call, parents)) is not None
        and not _filtered_profile_call(call, function, tree, relative)
    ]


def test_each_profile_serialization_has_filtered_values_and_withheld_sources():
    bad = []
    population = 0
    for path in _production_python_files():
        relative = str(path.relative_to(_REPO_ROOT))
        if relative in _FORWARDERS:
            continue
        tree = ast.parse(path.read_text())
        population += sum(
            isinstance(node, ast.Call) and _name(node) == _SERIALIZER for node in ast.walk(tree)
        )
        bad.extend(f"{relative}:{line}" for line in _unfiltered_profile_sites(tree, relative))
    assert population >= 4, "profile serialization population disappeared"
    assert not bad, bad


def test_profile_forwarder_preserves_both_boundary_arguments():
    tree = ast.parse((_BACKEND / "modules/ontology/entity_profiles/presentation.py").read_text())
    call = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == _SERIALIZER
    )
    assert {keyword.arg: ast.unparse(keyword.value) for keyword in call.keywords} == {
        "properties": "properties",
        "withheld": "withheld",
        "claim_group_filter": "claims.visible_claim_groups",
    }


def test_renderer_admits_values_before_operation_filtering_and_clears_quoted_summary():
    tree = ast.parse((_BACKEND / "modules/ontology/record_rendering.py").read_text())
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "admit_rendered"
    )
    calls = {
        name: [
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Call) and _name(node) == name
        ]
        for name in ("attach_readable_values", "required_operations", "operation_denials")
    }
    assert all(len(value) == 1 for value in calls.values())
    assert (
        calls["attach_readable_values"][0].lineno
        < calls["required_operations"][0].lineno
        < calls["operation_denials"][0].lineno
    )
    assert any(
        isinstance(node, ast.DictComp)
        and any(
            ast.unparse(condition) == "name not in refused"
            for generator in node.generators
            for condition in generator.ifs
        )
        for node in ast.walk(function)
    )
    assert any(
        isinstance(node, ast.Assign)
        and any(ast.unparse(target) == "row['context_summary']" for target in node.targets)
        and isinstance(node.value, ast.Constant)
        and node.value.value == ""
        for node in ast.walk(function)
    )
    assert any(
        isinstance(node, ast.If)
        and ast.unparse(node.test) == "'' in refused"
        and any(isinstance(inner, ast.Continue) for inner in node.body)
        for node in ast.walk(function)
    )


def test_network_live_profile_values_are_filtered_at_their_source():
    tree = ast.parse((_BACKEND / "api/network/entities.py").read_text())
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "entity_display"
    )
    calls = {
        name: [
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Call) and _name(node) == name
        ]
        for name in ("attach_readable_values", "withheld_fields", "redact_public_fields")
    }
    assert all(len(value) == 1 for value in calls.values())
    assert calls["attach_readable_values"][0].lineno < calls["redact_public_fields"][0].lineno
    assert ast.unparse(calls["redact_public_fields"][0].args[1]) == "withheld"


@pytest.mark.parametrize(
    ("path", "function_name", "renderer", "operation"),
    [
        (
            "modules/ontology/operations/agent_invocation.py",
            "_invoke_agent_task_for_operation",
            "render_entity",
            "agent",
        ),
        (
            "modules/lineage/bundle/serializers_primitives.py",
            "_serialize_entity",
            "render_entity",
            "export",
        ),
        ("modules/library/transfers/archive_content.py", "export_entry", "render_entity", "export"),
        (
            "modules/managed_pipelines/ontology_operation_helpers.py",
            "_entity_rows",
            "render_entities",
            "export",
        ),
    ],
)
def test_model_and_export_payloads_select_their_operation_at_each_render(
    path, function_name, renderer, operation
):
    tree = ast.parse((_BACKEND / path).read_text())
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == function_name
    )
    calls = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and _name(node) == renderer
    ]
    assert calls
    assert all(
        any(
            keyword.arg == "operation"
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value == operation
            for keyword in call.keywords
        )
        for call in calls
    )


@pytest.mark.parametrize(
    ("expression", "bad"),
    [
        ("safe", False),
        ("profile.profile_properties", True),
        ("None", True),
    ],
)
def test_profile_guard_follows_each_argument_instead_of_a_neighbour_filter(expression, bad):
    tree = ast.parse(
        f"from {_VISIBILITY} import visible_profile_properties\n"
        "def response(session,entity,profile):\n"
        "    safe = visible_profile_properties(session,entity=entity,"
        "profile_properties=profile.profile_properties)\n"
        "    first = entity_profile_to_public_dict(profile,properties=safe,"
        "withheld=frozenset(profile.profile_properties)-frozenset(safe))\n"
        f"    return entity_profile_to_public_dict(profile,properties={expression},"
        "withheld=frozenset(profile.profile_properties)-frozenset(safe))\n"
    )
    assert bool(_unfiltered_profile_sites(tree, "new.py")) is bad
