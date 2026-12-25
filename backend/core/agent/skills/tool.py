"""Load a task playbook and optional helper scripts on demand."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from backend.core.agent.contracts import Tool
from backend.core.agent.skills import (
    get_skill,
    read_skill_doc,
    read_skill_md,
    skill_names,
    skills_index_text,
)
from backend.core.agent.skills.staging import stage_skill_scripts

logger = logging.getLogger(__name__)


class LoadSkillTool(Tool):
    """Return a skill router and stage any importable helpers.

    The system prompt lists skills by name; this is the equivalent of opening
    their SKILL.md, so the full guidance and helper library only cost context
    when the task actually needs them.
    """

    def __init__(self, conversation_id: uuid.UUID | None = None) -> None:
        self._conversation_id = conversation_id

    def name(self) -> str:
        return "load_skill"

    def is_read_only(self) -> bool:
        return True

    def search_hint(self) -> str | None:
        return "load a task or deliverable playbook plus optional helper scripts"

    def schema(self) -> dict:
        skill_index = skills_index_text()
        return {
            "name": "load_skill",
            "description": (
                "Load the matching playbook before performing a supported task or "
                "producing a deliverable, and stage any helper library into "
                "run_python. Follow the returned router and its verification gates. "
                "Pass doc=<path from the router's index> to "
                "read a deeper guide.\n\n"
                + (skill_index or "Available skills: " + ", ".join(skill_names()) + ".")
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "enum": skill_names(),
                        "description": "Skill to load, e.g. 'docx'.",
                    },
                    "doc": {
                        "type": "string",
                        "description": (
                            "Optional deeper doc to read instead of the router, "
                            "e.g. 'tasks/transform.md' (paths come from the router)."
                        ),
                    },
                },
                "required": ["name"],
            },
        }

    async def execute(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        requested = tool_input.get("name")
        skill = get_skill(requested) if isinstance(requested, str) else None
        if skill is None:
            return {
                "error": (
                    f"unknown skill {requested!r}. "
                    + (skills_index_text() or "No skills are registered.")
                )
            }

        doc_path = tool_input.get("doc")
        if isinstance(doc_path, str) and doc_path.strip():
            content = read_skill_doc(skill, doc_path)
            if content is None:
                return {
                    "error": (
                        f"doc {doc_path!r} not found in skill {skill.name!r}; "
                        f"available docs: {', '.join(skill.docs) or '(none)'}"
                    )
                }
            return {
                "render_hint": "skill_doc",
                "skill": skill.name,
                "doc": doc_path,
                "content": content,
            }

        scripts_module = None
        if self._conversation_id is not None:
            try:
                scripts_module = stage_skill_scripts(self._conversation_id, skill)
            except Exception:
                logger.exception("Failed to stage skill scripts for %s", skill.name)
        result: dict[str, Any] = {
            "render_hint": "skill_loaded",
            "skill": skill.name,
            "title": skill.title,
            "scripts_module": scripts_module,
            "docs": list(skill.docs),
            "router": read_skill_md(skill),
        }
        if skill.tools:
            # The router names these tools, but query-tier tools are
            # deferred on a routed turn and never appear in the prompt's
            # callable list, so following the playbook would mean calling
            # names the model cannot see. Say which they are and how to
            # pull them in, rather than leaving the reference dangling.
            # Deliberately one string rather than a list. The loop bounds
            # tool results by shortening collections, and load_skill takes
            # no paging parameters, so a list here is a collection that can
            # be silently trimmed with no way to ask for the rest. These
            # names are the whole point of the field: a partial list sends
            # the agent to a playbook it cannot follow.
            joined = ", ".join(skill.tools)
            result["required_tools"] = joined
            result["required_tools_hint"] = (
                f"This playbook calls: {joined}. Any of those not already in your "
                "available tools must be loaded first with tool_search, using "
                f'query "select:{",".join(skill.tools)}".'
            )
        return result
