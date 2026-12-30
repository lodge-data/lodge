"""What the agent is told must exist, and must not tell it to babysit.

An instruction that names a tool, action or field that is gone sends the agent
into a dead end it cannot see. The host waits for background work, so no text
may ask the agent to poll or to manage a goal it has no tool for.
"""

from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

BACKEND = Path(__file__).resolve().parents[3]
AGENT = BACKEND / "core" / "agent"
APP_SOURCE = BACKEND.parent / "frontend" / "src" / "modules" / "research-agent" / "workspaces"

_NAME = re.compile(r"`([a-z]+(?:_[a-z0-9]+)+)[`(]|\baction=['\"]?([a-z_]+)")
_POLL = re.compile(r"[^.]*\b(?:[Pp]oll|[Kk]eep checking|check (?:back|again) (?:in|every))\b[^.]*")
_GOAL_TOOL = re.compile(r"\b(?:create_goal|update_goal|get_goal)\b")

#: Named by a skill to say they are wrong to use.
_NAMED_AS_WRONG = {"undecided_pairs", "source_join_columns", "fact_value"}
#: A pipeline's agent task still runs toward a goal and has the goal tools.
_GOAL_TEXT = {"goal_tools.py", "goal_continuation.py"}
#: Words about an app's own code or about a pipeline, not about the agent.
_POLL_ABOUT_SOMETHING_ELSE = {
    "sdk_host_reference.py",
    "patch_reference.py",
    "tool_schema.py",
    "tool_schema_agent_nodes.py",
    "contract.py",
    "workflow_automation.py",
    "tool_schema_pipeline_nodes.py",
}


def _docstrings(tree: ast.AST) -> set[int]:
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        first = node.body[0] if node.body else None
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
            found.add(id(first.value))
    return found


@lru_cache(maxsize=1)
def _known_names_and_texts() -> tuple[frozenset[str], tuple[tuple[Path, str], ...]]:
    """Every identifier or standalone string in the code, and every text the agent reads."""
    known: set[str] = {path.name for path in (AGENT / "skills" / "packages").iterdir()}
    texts: list[tuple[Path, str]] = []
    for path in BACKEND.rglob("*.py"):
        if {"tests", "evals"} & set(path.parts):
            continue
        tree = ast.parse(path.read_text())
        docstrings = _docstrings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                known.add(node.name)
            elif isinstance(node, ast.arg | ast.keyword):
                known.add(node.arg or "")
            elif isinstance(node, ast.Attribute):
                known.add(node.attr)
            elif isinstance(node, ast.Name):
                known.add(node.id)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if re.fullmatch(r"[\w.-]+", node.value):
                    known.update(node.value.split("."))
                elif AGENT in path.parents and id(node) not in docstrings:
                    texts.append((path, node.value))
    for path in APP_SOURCE.glob("*.ts"):
        known.update(re.findall(r'"(\w+)"', path.read_text()))
    texts.extend((path, path.read_text()) for path in AGENT.rglob("*.md"))
    return frozenset(known), tuple(texts)


def test_every_name_the_agent_is_told_exists() -> None:
    known, texts = _known_names_and_texts()
    assert len(texts) > 1000, "the check must actually read the agent's texts"
    missing = {
        f"{path.relative_to(BACKEND)}: {name}"
        for path, text in texts
        for match in _NAME.finditer(text)
        if (name := match.group(1) or match.group(2)) not in known | _NAMED_AS_WRONG
    }
    assert not missing, f"The agent is told about things that do not exist: {sorted(missing)}"


def test_no_text_tells_the_agent_to_poll() -> None:
    _, texts = _known_names_and_texts()
    polling = {
        f"{path.relative_to(BACKEND)}: {match.group(0).strip()[:160]}"
        for path, text in texts
        if path.name not in _POLL_ABOUT_SOMETHING_ELSE
        for match in _POLL.finditer(text)
        if not re.search(r"\b(?:not|never)\b", match.group(0), re.IGNORECASE)
    }
    assert not polling, f"Point these at `await_background_work`: {sorted(polling)}"


def test_only_goal_runs_are_told_about_goal_tools() -> None:
    _, texts = _known_names_and_texts()
    named = {
        str(path.relative_to(BACKEND))
        for path, text in texts
        if path.name not in _GOAL_TEXT and _GOAL_TOOL.search(text)
    }
    assert not named, f"A chat has no goal tools, but these texts name them: {sorted(named)}"
