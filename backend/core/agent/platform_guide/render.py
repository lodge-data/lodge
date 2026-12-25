"""Render the platform guide as agent instructions.

``platform_guide_markdown`` is short enough to sit in every agent's base
instructions. ``ui_guide_markdown`` is the complete interface map, read on
demand. Both come from the same registry, so the in-product agent, MCP
clients and coding agents can never be told different things.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from backend.core.agent.platform_guide.learning import learning_hint_sentence
from backend.core.agent.platform_guide.model import AUDIENCES, GUIDE_DIR, Guide, current_guide

UI_TOPIC = "ui"
PLATFORM_TOPIC = "platform"
UI_SKILL = "lodge_interface"
UI_SKILL_PATH = GUIDE_DIR.parent / "skills" / "packages" / UI_SKILL / "SKILL.md"
MCP_MAP_HINT = f"get_lodge_instructions(topic={UI_TOPIC!r})"
CHAT_MAP_HINT = f'load_skill name="{UI_SKILL}"'

_AUDIENCE_TITLES = {
    "member": "Signed-in pages",
    "public": "Pages that work without a project session",
    "system": "Other",
}


def _navigation_line(item: dict[str, Any], purpose: str) -> str:
    where = (
        "opens Ontology Studio"
        if item["opens_studio"]
        else f"/projects/{{project_id}}/{item['path']}"
    )
    needs = f" Needs {item['capability']}." if item["capability"] else ""
    return f"- **{item['label']}** ({where}). {purpose}{needs}"


def _shell_section(guide: Guide) -> list[str]:
    lines = ["### Where things are", ""]
    lines += [
        f"- **{region['name']}**: {region['where']} {region['purpose']}" for region in guide.shell
    ]
    lines += ["", "### Project navigation (left sidebar, top to bottom)", ""]
    lines += [
        _navigation_line(item, guide.navigation_purposes[item["path"]])
        for item in guide.facts["project_navigation"]
    ]
    return lines


def _rule_lines(rule: dict[str, Any]) -> list[str]:
    return [
        f"#### {rule['id']}",
        "",
        f"- When: {rule['when']}",
        f"- Do: {rule['do']}",
        f"- Never: {rule['never']}",
        f"- Why: {rule['why']}",
        "",
    ]


def app_styling_markdown() -> str:
    """Render the canonical styling rule for app authoring surfaces."""
    rule = next(rule for rule in current_guide().rules if rule["id"] == "apps.use-lodge-styling")
    return "\n".join(_rule_lines(rule)).rstrip()


def platform_guide_markdown(map_hint: str, learn_hint: str, guide: Guide | None = None) -> str:
    """The always-loaded guide.

    ``map_hint`` and ``learn_hint`` name how this agent reads the full page map
    and the index of lessons and how-to videos.
    """

    if guide is None:
        return _current_platform_guide(map_hint, learn_hint)
    lines = [
        "## Lodge interface and built-in features",
        "",
        "This describes the Lodge the person is using. Use it to guide them to the right "
        "place and to avoid rebuilding what Lodge already provides. Fill links with real "
        f"ids. For the complete page map, including administration, use {map_hint}. "
        + learning_hint_sentence(learn_hint),
        "",
        *_shell_section(guide),
        "",
        "### Rules",
        "",
    ]
    for rule in guide.rules:
        lines += _rule_lines(rule)
    return "\n".join(lines).rstrip()


@lru_cache(maxsize=None)
def _current_platform_guide(map_hint: str, learn_hint: str) -> str:
    return platform_guide_markdown(map_hint, learn_hint, current_guide())


def _access_text(access: dict[str, Any]) -> str:
    kind = access["kind"]
    if kind == "systemOnly":
        return "system administrators only"
    if kind == "markingOperator":
        return "people with authority over a marking"
    joiner = " or " if kind == "anyOf" else " and "
    return joiner.join(access["capabilities"])


def _admin_lines(guide: Guide) -> list[str]:
    lines = ["### Administration pages", ""]
    for page in guide.facts["admin_navigation"]:
        plan = (
            f" Requires the {page['required_entitlement']} plan."
            if page.get("required_entitlement")
            else ""
        )
        lines.append(
            f"- {page['group']} > **{page['label']}** ({page['path']}): {page['description']}. "
            f"Who: {_access_text(page['access'])}.{plan}"
        )
    lines += ["", "Admin pages reached from links inside other admin pages:", ""]
    lines += [
        f"- {route['path']}: {_access_text(route['access'])}"
        for route in guide.facts["admin_unlisted_routes"]
    ]
    return lines


def ui_skill_markdown(guide: Guide | None = None) -> str:
    """The generated ``lodge_interface`` skill: the full map for the in-product agent."""

    return (
        "<!-- Generated from backend/core/agent/platform_guide by "
        "scripts/check-platform-guide.py --generate. Do not edit. -->\n\n"
        + ui_guide_markdown(guide)
        + "\n"
    )


def ui_guide_markdown(guide: Guide | None = None) -> str:
    if guide is None:
        return _current_ui_guide()
    lines = ["## Lodge interface map", "", *_shell_section(guide), ""]
    for audience in AUDIENCES:
        routes = [route for route in guide.routes if route["audience"] == audience]
        if not routes:
            continue
        lines += [f"### {_AUDIENCE_TITLES[audience]}", ""]
        lines += [f"- {route['path']} ({route['name']}): {route['purpose']}" for route in routes]
        lines.append("")
    lines += _admin_lines(guide)
    return "\n".join(lines).rstrip()


@lru_cache(maxsize=1)
def _current_ui_guide() -> str:
    return ui_guide_markdown(current_guide())
