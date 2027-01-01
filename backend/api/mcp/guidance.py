"""Agent guidance read from canonical product documentation."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from backend.api.public_contract import instruction_topics, public_exclusions, public_operations
from backend.core.agent.platform_guide import (
    LEARN_TOPIC,
    MCP_LEARN_HINT,
    MCP_MAP_HINT,
    PLATFORM_TOPIC,
    UI_TOPIC,
    learning_markdown,
    platform_guide_markdown,
    ui_guide_markdown,
)
from backend.core.agent.platform_guide.render import app_styling_markdown

REPO_ROOT = Path(__file__).resolve().parents[3]


def app_sdk_instructions() -> str:
    """Serve the complete contract used by Lodge's own app-building agent."""
    from backend.core.agent.app_workspace.sdk_reference import app_sdk_reference

    return (
        "## Complete App Workspace SDK reference\n\n"
        "This is the canonical @lodge/sdk reference, also used by Lodge's internal agent. "
        "Use these named imports inside native apps. Do not ask the user to supply an SDK "
        "reference or Lodge URL. REST/MCP methods and App SDK exports are distinct surfaces.\n\n"
        "```json\n" + json.dumps(app_sdk_reference(), indent=2) + "\n```"
    )


#: Most people who ask for a change know neither branches nor app ids, so the
#: agent does that part and gives them something to open.
SEE_IT_FIRST_RULE = (
    "When someone wants an app to show or do something it does not yet, give them a version "
    "to open, without asking how. (To see an app as it is, just send its link.) Find the app "
    "with list_app_workspaces; when several could be meant, ask which by name. Create a branch "
    "named after what they asked for, in their words, edit "
    "the app there under the same app id, and check that it compiles. Then answer with the "
    "get_app_preview_link link for that branch and one sentence on what changed. Say the "
    "version everyone uses has not changed and that this one stays under Your test versions "
    "in their My files. For the next change to the same request, keep using that branch. Do "
    "not mention branches, ids or revisions unless they do. Change Main only when they ask "
    "for it to go live, and merge only when this connection may; otherwise tell them who can. "
    "If this connection may not create branches or edit apps, say which permission is missing "
    "instead of editing Main."
)


def app_building_instructions() -> str:
    """The rules Lodge's own app agent builds by, with this connection's tools."""
    from backend.core.agent.app_workspace.building_rules import (
        APP_FRAME_RULE,
        COMPANION_OBJECT_RULE,
        DATA_RULES,
        DURABLE_STATE_RULE,
        FINISH_CHECKLIST,
        LAYOUT_RULES,
        NATIVE_VIEWS_RULE,
        NONFUNCTIONAL_CONTENT_RULE,
        STARTER_APP_RULE,
    )

    layout = "".join(f"- {rule}\n" for rule in LAYOUT_RULES)
    data = "".join(f"- {rule}\n" for rule in DATA_RULES)

    return (
        "## Building an app\n\n"
        "Lodge's own app agent builds by these rules, and an app written over MCP is held "
        "to the same ones. Read them before writing app source.\n\n"
        "- Build what the person approved. When they agreed to a layout, a set of pages, "
        "or names, implement that structure; ask with a decision card before departing "
        "from it.\n"
        f"- {SEE_IT_FIRST_RULE}\n"
        "- Read first: get_app_workspace and get_app_workspace_file for the current source "
        "and revision, get_effective_ontology and list_operation_types for the records, "
        "properties and governed actions the app will use. Model missing state and actions "
        "in the ontology before writing the app.\n"
        f"- {STARTER_APP_RULE} create_app_workspace without source_files makes this app.\n"
        f"- {NATIVE_VIEWS_RULE}\n"
        f"- {DURABLE_STATE_RULE} {COMPANION_OBJECT_RULE}\n"
        f"- {APP_FRAME_RULE}\n"
        f"{data}"
        f"{layout}"
        "- Test governed decisions on a branch: open the app with the branch in its link, "
        "make each decision once, and confirm the record and its history changed. Give every "
        "operation a clear domain name — never leave generic 'Ontology Operation' drafts "
        "on a branch. Records copied onto a branch get new ids there, so read ids from the "
        "branch, never from Main.\n"
        "- For multi-file App Workspace or external @lodge-labs/sdk development from a local "
        "coding agent (Claude Code, Codex, Cursor), prefer `@lodge-labs/cli`: pull the app "
        "with `lodge app pull`, generate typed ontology and operation contracts with "
        "`lodge types` instead of hand-maintaining a `model.ts`, validate locally with "
        "`lodge app check`, push deltas with `lodge app push --verify-build`, and review "
        "branch readiness with `lodge branch diff`.\n"
        f"- {NONFUNCTIONAL_CONTENT_RULE}\n"
        "- After every write, act on source_findings. A successful write is not evidence "
        "the app works: a publication build (start_app_publication_build, then "
        "get_app_publication_build) compiles the saved source without publishing it, and "
        "get_app_preview_link gives the person the link to open it.\n"
        f"- {FINISH_CHECKLIST}"
    )


def _app_authoring_instructions() -> str:
    return f"{app_building_instructions()}\n\n{app_styling_markdown()}"


def document_section(topic: dict[str, Any], root: Path = REPO_ROOT) -> str:
    """Read a complete Markdown section; fail on a missing or ambiguous heading."""
    lines = (root / topic["document"]).read_text(encoding="utf-8").splitlines()
    heading = topic["heading"]
    starts = [i for i, line in enumerate(lines) if line == heading]
    if len(starts) != 1:
        raise ValueError(f"Expected one {heading!r} in {topic['document']}")
    start = starts[0]
    level = len(heading) - len(heading.lstrip("#"))
    end = len(lines)
    fenced = False
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.startswith("```"):
            fenced = not fenced
        match = re.match(r"^(#{1,6}) ", line)
        if not fenced and match and len(match[1]) <= level:
            end = index
            break
    result = "\n".join(lines[start:end]).strip()
    if not result.removeprefix(heading).strip():
        raise ValueError(f"Empty guidance section {heading!r}")
    return result


def source_digest(topic: dict[str, Any], root: Path = REPO_ROOT) -> str:
    """Hash names and complete contents, detecting additions and removals too."""
    paths: set[Path] = set()
    for pattern in topic["source_globs"]:
        matches = {path for path in root.glob(pattern) if path.is_file()}
        if not matches:
            raise ValueError(f"Instruction source pattern has no files: {pattern}")
        paths.update(matches)
    if not paths:
        raise ValueError("Instruction topic has no reviewed sources")
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


_GUIDE_SOURCE = "Source: backend/core/agent/platform_guide (generated from Lodge's interface code)"
_LEARNING_SOURCE = "Source: backend/core/agent/platform_guide/learning.json"


def topic_names() -> list[str]:
    return [PLATFORM_TOPIC, UI_TOPIC, LEARN_TOPIC, *instruction_topics()]


def topic_instructions(name: str) -> str:
    if name == PLATFORM_TOPIC:
        return f"{_GUIDE_SOURCE}\n\n{platform_guide_markdown(MCP_MAP_HINT, MCP_LEARN_HINT)}"
    if name == UI_TOPIC:
        return f"{_GUIDE_SOURCE}\n\n{ui_guide_markdown()}"
    if name == LEARN_TOPIC:
        return f"{_LEARNING_SOURCE}\n\n{learning_markdown()}"
    topics = instruction_topics()
    if name not in topics:
        raise ValueError(f"Unknown instruction topic {name!r}; choose {', '.join(topic_names())}")
    topic = topics[name]
    excluded = [op for op in public_exclusions() if op["instructions"] == name]
    parts = [f"Source: {topic['document']} ({topic['heading']})", document_section(topic)]
    if name == "apps":
        parts.insert(0, _app_authoring_instructions())
        parts.append(app_sdk_instructions())
    if excluded:
        parts.append(
            "## Product controls outside this MCP connection\n\n"
            "These controls exist in Lodge. Their exclusion does not mean the capability is absent."
        )
        parts.extend(f"- {op['method'].upper()} {op['path']}: {op['reason']}" for op in excluded)
    return "\n\n".join(parts)


def default_instructions() -> str:
    topics = instruction_topics()
    parts = [
        "## Product capabilities and connection limits\n\n"
        "A missing MCP tool is not evidence that Lodge lacks a product capability. "
        "Read the relevant topic before advising on access, publishing or supported workflows. "
        "Call get_lodge_instructions with topic set to: " + ", ".join(topic_names()) + ". "
        "Topics include the reasons product controls stay outside the public API. "
        "A tool's credential scope is not the user's project authority. "
        "Do not infer an app's upload, review or training behavior "
        "from branch or publish permissions; "
        "inspect its actual calls and configured jobs."
    ]
    parts.append(app_building_instructions())
    parts.append(platform_guide_markdown(MCP_MAP_HINT, MCP_LEARN_HINT))
    parts.extend(document_section(topic) for topic in topics.values() if topic["default"])
    parts.append(app_sdk_instructions())
    return "\n\n".join(parts)


def operation_topic(method: str, path: str) -> str | None:
    return next(
        (
            op["instructions"]
            for op in public_operations()
            if op["method"] == method.lower() and op["path"] == path
        ),
        None,
    )


# Tools that save app source. Chat clients may drop the connect-time text and
# agents may never read the apps topic, so each successful write carries the
# rules the source is held to, at the moment the agent is writing it.
APP_SOURCE_WRITES = frozenset(
    {
        ("POST", "/api/app-workspaces"),
        ("PATCH", "/api/app-workspaces/{workspace_id}"),
    }
)


def app_rules_for_write() -> str:
    return (
        "Lodge returns these rules with every app source write. Check the source you just "
        "saved against them and fix what departs before reporting the app finished. The "
        "complete @lodge/sdk reference is in get_lodge_instructions(topic='apps').\n\n"
        + _app_authoring_instructions()
    )
