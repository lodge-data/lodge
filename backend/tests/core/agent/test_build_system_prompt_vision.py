"""The base prompt is stable; capabilities describe their own contracts."""

from __future__ import annotations

from backend.core.agent.prompts import build_system_prompt


class _FakeTool:
    def __init__(self, name: str) -> None:
        self._name = name

    def name(self) -> str:
        return self._name


def test_vision_support_does_not_mutate_base_instructions() -> None:
    prompt = build_system_prompt(
        "Demo",
        [_FakeTool("run_python")],
        supports_vision_images=True,
    )
    without_vision = build_system_prompt(
        "Demo",
        [_FakeTool("run_python")],
        supports_vision_images=False,
    )
    assert prompt == without_vision


def test_prompt_keeps_codex_autonomy_and_lodge_runtime_contracts() -> None:
    prompt = build_system_prompt(
        "Demo",
        [_FakeTool("execute_shell"), _FakeTool("build_workspace_asset")],
    )
    normalized = " ".join(prompt.split())

    assert "until their goal is genuinely handled" in normalized
    assert "A progress update, plan, diagnosis" in normalized
    assert "Do not stop at analysis, a plan, partial implementation" in normalized
    assert "or test fails, inspect the failure" in normalized
    assert '"until completion", "babysit"' in normalized
    assert "generated Lodge SDK" in normalized
    assert "a representative subset" in normalized
    assert "Discovery before automation" in prompt
    assert "Inspect targets one at a time" in normalized
    assert "Do not create workflows or connectors" in normalized
    assert "brute-force a grid of guessed URLs" in normalized
    assert "Public web research" in prompt
    assert "zero-configuration DDGS provider" in normalized
    assert "invoke the tool before reporting a search blocker" in normalized
    assert "Search iteratively" in normalized
    assert "A weak or empty query is a reason to reformulate" in normalized
    assert "durable goal" not in normalized and "create_goal" not in normalized
    assert "call `await_background_work` with the run ids" in normalized
    assert "Before saying that you cannot do something" in normalized
    assert "implementation error" not in normalized


def test_prompt_keeps_the_sdk_shell_contract_whenever_the_shell_is_present() -> None:
    prompt = build_system_prompt("Demo", [_FakeTool("tool_search"), _FakeTool("execute_shell")])
    normalized = " ".join(prompt.split())

    assert "persistent sandboxed shell" in normalized
    assert "generated Lodge SDK" in normalized
    assert "This chat has no shell" not in normalized
    assert "OS sandbox for the generated Lodge SDK shell is unavailable" not in normalized


def test_prompt_without_a_delegated_shell_points_at_direct_tools() -> None:
    prompt = build_system_prompt("Demo", [_FakeTool("update_plan"), _FakeTool("tool_search")])
    normalized = " ".join(prompt.split())

    assert "This chat has no shell" in normalized
    assert "use `tool_search` to find the capability" in normalized
    assert "persistent sandboxed shell" not in normalized
    assert "lodge tools" not in normalized


def test_prompt_makes_tenant_theme_the_app_workspace_default() -> None:
    prompt = build_system_prompt("Demo", [_FakeTool("build_workspace_asset")])
    normalized = " ".join(prompt.split())

    for phrase in (
        "App workspace visual default",
        "active Semantic Lodge tenant theme",
        "default baseline, not a rigid constraint",
        "prefer Lodge semantic tokens or utilities",
        "deliberate custom visual direction",
    ):
        assert phrase in normalized
