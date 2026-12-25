"""What Lodge is, where things are, and how to use it: one registry for every agent."""

from backend.core.agent.platform_guide.learning import (
    CHAT_LEARN_HINT,
    LEARN_SKILL,
    LEARN_TOPIC,
    MCP_LEARN_HINT,
    learning_markdown,
    learning_skill_markdown,
)
from backend.core.agent.platform_guide.render import (
    CHAT_MAP_HINT,
    MCP_MAP_HINT,
    PLATFORM_TOPIC,
    UI_SKILL,
    UI_TOPIC,
    platform_guide_markdown,
    ui_guide_markdown,
    ui_skill_markdown,
)

__all__ = [
    "CHAT_LEARN_HINT",
    "CHAT_MAP_HINT",
    "LEARN_SKILL",
    "LEARN_TOPIC",
    "MCP_LEARN_HINT",
    "MCP_MAP_HINT",
    "PLATFORM_TOPIC",
    "UI_SKILL",
    "UI_TOPIC",
    "learning_markdown",
    "learning_skill_markdown",
    "platform_guide_markdown",
    "ui_guide_markdown",
    "ui_skill_markdown",
]
