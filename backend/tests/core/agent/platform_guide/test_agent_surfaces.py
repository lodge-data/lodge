"""Every Lodge agent receives the same platform guide."""

from __future__ import annotations

import pytest

from backend.api.mcp.guidance import default_instructions, topic_instructions
from backend.core.agent.platform_guide import (
    CHAT_LEARN_HINT,
    CHAT_MAP_HINT,
    LEARN_SKILL,
    MCP_LEARN_HINT,
    MCP_MAP_HINT,
    UI_SKILL,
    learning_skill_markdown,
    platform_guide_markdown,
    ui_skill_markdown,
)
from backend.core.agent.platform_guide.learning import doc_url
from backend.core.agent.prompts import build_system_prompt
from backend.core.agent.skills import get_skill, read_skill_md


class _Tool:
    def __init__(self, name: str) -> None:
        self._name = name

    def name(self) -> str:
        return self._name


def test_in_product_agent_prompt_carries_the_guide_and_its_map_skill() -> None:
    prompt = build_system_prompt("Demo", [_Tool("execute_shell")])

    assert platform_guide_markdown(CHAT_MAP_HINT, CHAT_LEARN_HINT) in prompt
    assert "#### apps.chat-is-built-in" in prompt
    assert 'read load_skill name="lodge_learning"' in prompt


def test_mcp_default_instructions_carry_the_same_guide() -> None:
    instructions = default_instructions()
    assert platform_guide_markdown(MCP_MAP_HINT, MCP_LEARN_HINT) in instructions
    assert "read get_lodge_instructions(topic='learn')" in instructions


@pytest.mark.parametrize(
    "topic, expected",
    [("platform", "#### access.share-through-members"), ("ui", "/admin/integrations")],
)
def test_mcp_topics_serve_the_guide_and_the_full_map(topic: str, expected: str) -> None:
    assert expected in topic_instructions(topic)


def test_unknown_topics_list_the_guide_topics() -> None:
    with pytest.raises(ValueError, match="choose platform, ui, learn, "):
        topic_instructions("nope")


def test_interface_skill_is_registered_and_generated_from_the_registry() -> None:
    skill = get_skill(UI_SKILL)

    assert skill is not None
    assert read_skill_md(skill) == ui_skill_markdown()


def test_the_learn_topic_sends_people_to_the_first_lesson_and_its_page() -> None:
    text = topic_instructions("learn")

    assert "Source: backend/core/agent/platform_guide/learning.json" in text
    assert "### Where to start: Lodge Operator Training" in text
    assert "**Lesson 1: What Lodge is**" in text
    assert "https://www.youtube.com/watch?v=gCDA0G8oOP8" in text
    assert "https://docs.lodgelabs.ai/course/what-lodge-is" in text


def test_learning_skill_is_registered_and_generated_from_the_index() -> None:
    skill = get_skill(LEARN_SKILL)

    assert skill is not None
    assert "where do i start" in skill.deliverable_kinds
    assert read_skill_md(skill) == learning_skill_markdown()


@pytest.mark.parametrize(
    "doc, url",
    [
        ("docs/course/01-what-lodge-is.md", "https://docs.lodgelabs.ai/course/what-lodge-is"),
        ("docs/connectors/gmail.md", "https://docs.lodgelabs.ai/connectors/gmail"),
        ("docs/how-tos/index.md", "https://docs.lodgelabs.ai/how-tos"),
    ],
)
def test_doc_urls_follow_the_docs_site_routes(doc: str, url: str) -> None:
    assert doc_url("https://docs.lodgelabs.ai", doc) == url
