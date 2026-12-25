"""A skill may not name a tool that does not exist.

Skills are loaded lazily and most tools are deferred until a turn is
routed, so a playbook can instruct the agent to call a tool that is not
in its callable list, and nothing in the system notices. The resolution
skill shipped telling the agent to reconcile embeddings and read the
review band when neither had an agent verb at all: instructions with no
referent, which read as disobedience when the agent could not follow
them.

Declaring the dependency in manifest.json makes that checkable here, and
lets load_skill tell the agent which tools to pull in.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from backend.core.agent.skills import get_skill, skill_names

_AGENT_ROOT = Path(__file__).resolve().parents[4] / "backend" / "core" / "agent"


def _declared_tool_names() -> set[str]:
    """Every string a Tool subclass returns from ``name()``.

    Parsed rather than imported: instantiating tools needs projects and
    sessions, and the tool name is a literal in every implementation.
    """

    names: set[str] = set()
    for path in _AGENT_ROOT.rglob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):  # pragma: no cover - unparseable file
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or node.name != "name":
                continue
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Return)
                    and isinstance(inner.value, ast.Constant)
                    and isinstance(inner.value.value, str)
                ):
                    names.add(inner.value.value)
    return names


def test_tool_name_scan_finds_the_registry() -> None:
    """Guard the instrument: an empty scan would pass every test below."""

    found = _declared_tool_names()
    assert len(found) > 20
    # Anchor on tools that must exist for the scan to be meaningful.
    assert {"load_skill", "apply_resolution_name_rules"} <= found


@pytest.mark.parametrize("skill_name", sorted(skill_names()))
def test_every_declared_skill_tool_exists(skill_name: str) -> None:
    skill = get_skill(skill_name)
    assert skill is not None
    universe = _declared_tool_names()
    missing = sorted(set(skill.tools) - universe)
    assert not missing, (
        f"skill {skill_name!r} declares tools that no Tool implements: {missing}. "
        "A playbook naming a tool the agent cannot call reads as the agent "
        "ignoring the playbook."
    )


def test_resolution_skill_declares_the_tools_its_router_calls() -> None:
    """The router's named tools and the manifest must not drift apart."""

    skill = get_skill("resolution")
    assert skill is not None
    router = (skill.path / "SKILL.md").read_text(encoding="utf-8")

    declared = set(skill.tools)
    universe = _declared_tool_names()
    # Any real tool name the prose mentions in backticks has to be declared,
    # otherwise load_skill will not tell the agent to load it.
    mentioned = {
        token for token in re.findall(r"`([a-z_][a-z0-9_]*)`", router) if token in universe
    }
    undeclared = sorted(mentioned - declared)
    assert not undeclared, f"SKILL.md calls {undeclared} but manifest.json does not declare them"


def _workspace_actions() -> set[str]:
    """Every action the multiplexer tools named by skill routers accept.

    Resolution verbs mostly live as actions on two tools rather than as
    tools of their own, so validating tool names alone leaves the same
    dangling-reference hole one level down: a router can say
    action="read_review_band" forever without anything noticing. The
    governed-changes router drives operation runs the same way.
    """

    from backend.core.agent.ontology_operation_control_tool import (
        ControlOntologyOperationTool,
    )
    from backend.core.agent.ontology_workspace.control_tool import (
        OntologyWorkspaceControlTool,
    )
    from backend.core.agent.ontology_workspace.query_tool import (
        QueryOntologyWorkspaceTool,
    )

    actions: set[str] = set()
    for cls in (
        QueryOntologyWorkspaceTool,
        OntologyWorkspaceControlTool,
        ControlOntologyOperationTool,
    ):
        schema = cls.schema(cls.__new__(cls))
        enum = schema["parameters"]["properties"]["action"].get("enum", [])
        actions.update(str(value) for value in enum)
    return actions


def test_workspace_action_scan_finds_actions() -> None:
    """Guard the instrument before trusting the assertion below."""

    actions = _workspace_actions()
    assert len(actions) > 10
    assert "start_resolution_run" in actions


def test_skill_routers_only_name_real_actions() -> None:
    """Every action="..." a playbook mentions must actually be dispatchable."""

    actions = _workspace_actions()
    offenders: list[str] = []
    for skill_name in skill_names():
        skill = get_skill(skill_name)
        assert skill is not None
        router = (skill.path / "SKILL.md").read_text(encoding="utf-8")
        for mentioned in re.findall(r'action="([a-z_][a-z0-9_]*)"', router):
            if mentioned not in actions:
                offenders.append(f"{skill_name}: {mentioned}")

    assert not offenders, "skill routers name workspace actions that do not exist: " + ", ".join(
        sorted(offenders)
    )


def test_resolution_skill_covers_the_whole_cycle() -> None:
    """The failure mode was a skill that only documented its author's feature.

    Steps 5 to 7 were prose with no tool names, so an agent following it
    could rule names and then had nowhere to go. These assertions are
    deliberately about coverage of the cycle, not wording.
    """

    skill = get_skill("resolution")
    assert skill is not None
    router = (skill.path / "SKILL.md").read_text(encoding="utf-8").lower()

    for topic in (
        "strategy",  # the disabled-contract trap
        "embedding",  # the semantic lane precondition
        "activation_gate_blocked",  # a completed run that merged nothing
        "embedding_ann_blind_entities",  # a completed run that under-blocked
        "review band",  # reading the result
        "start_resolution_run",  # actually running it
    ):
        assert topic in router, f"resolution SKILL.md never mentions {topic!r}"
