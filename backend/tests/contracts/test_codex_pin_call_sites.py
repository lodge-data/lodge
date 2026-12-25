"""Which workloads may override the operator's model choice.

``get_preferred_codex_agent`` ignores the ``agent_model`` setting and resolves
a ChatGPT Codex model from the registry regardless. That is correct for
policy-bound work and wrong for everything else, and the difference is
invisible at the call site -- the research stream used it for months, so
switching models left research on Codex until Codex rate-limited, with the
model picker still displaying the chosen model as the default.

This pins the allowed set in both directions: a new caller has to be a
deliberate decision, and removing the pin from adjudication has to be one too.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

# Entity-resolution adjudication is categorical and quality-gated, and agent
# goals are judged against that same bar, so both pin the model rather than
# letting an ordinary chat preference move resolution outcomes.
ALLOWED_CODEX_PIN_CALLERS = {
    # Adjudication is categorical and quality-gated; a chat preference must not
    # move resolution outcomes.
    "modules/ontology/identity_resolution/candidates/llm_judge_dispatch.py",
    # Goal completion is judged against that same bar.
    "workers/agent_goals.py",
}


def _callers_of(symbol: str) -> set[str]:
    found: set[str] = set()
    for path in BACKEND.rglob("*.py"):
        rel = path.relative_to(BACKEND).as_posix()
        if rel.startswith("tests/") or rel.startswith("scripts/"):
            continue
        if rel == "core/llm/dispatch.py":
            continue  # the definition site
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = getattr(fn, "id", None) or getattr(fn, "attr", None)
                if name == symbol:
                    found.add(rel)
    return found


def test_only_policy_bound_workloads_pin_codex():
    assert _callers_of("get_preferred_codex_agent") == ALLOWED_CODEX_PIN_CALLERS


def test_only_resolution_adjudication_selects_an_exact_model():
    # The resolution judge selects its model by id; any other caller doing so
    # would be a new policy-bound workload and has to be a deliberate decision.
    assert _callers_of("get_agent_for_model") == {
        "modules/ontology/identity_resolution/candidates/llm_judge_dispatch.py",
    }


def test_research_follows_the_configured_model():
    # The reported bug: research ignored the setting and burned Codex quota.
    assert "api/research/stream.py" in _callers_of("get_active_agent")
    assert "api/research/stream.py" not in _callers_of("get_preferred_codex_agent")


def test_pipeline_agent_tasks_follow_the_configured_model():
    # Same defect, second surface: automations kept spending Codex quota after
    # the operator had switched providers. Found by the caller-set assertion
    # above rather than by inspection, which is the reason it is asserted.
    runtime = "modules/managed_pipelines/agent_task_runtime.py"
    assert runtime in _callers_of("get_active_agent")
    assert runtime not in _callers_of("get_preferred_codex_agent")
