"""The course lessons and how-to videos, for agents to send people to.

``learning.json`` lists the Lodge Operator Training lessons and the short
how-to videos, each with its docs page and video. ``learning_markdown`` renders
it for both kinds of agent: MCP clients read it as
``get_lodge_instructions(topic='learn')`` and the in-product agent loads it as
the generated ``lodge_learning`` skill. ``scripts/check-platform-guide.py``
checks that every page is published and embeds its video.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.core.agent.platform_guide.model import GUIDE_DIR

LEARN_TOPIC = "learn"
LEARN_SKILL = "lodge_learning"
LEARN_SKILL_PATH = GUIDE_DIR.parent / "skills" / "packages" / LEARN_SKILL / "SKILL.md"
LEARNING_PATH = GUIDE_DIR / "learning.json"
MCP_LEARN_HINT = f"get_lodge_instructions(topic={LEARN_TOPIC!r})"
CHAT_LEARN_HINT = f'load_skill name="{LEARN_SKILL}"'

_WATCH = "https://www.youtube.com/watch?v="
_PLAYLIST = "https://www.youtube.com/playlist?list="
_NUMBER_PREFIX = re.compile(r"^\d+-")


def learning_hint_sentence(learn_hint: str) -> str:
    """The always-loaded pointer to the index, worded for one kind of agent."""

    return (
        "When someone asks where to start with Lodge or how to do something in it, "
        f"read {learn_hint} and send them the matching lesson or how-to: its video and its "
        "docs page."
    )


def doc_url(docs_url: str, doc: str) -> str:
    """The published URL of a docs/ page, as Docusaurus routes it.

    Docusaurus drops the ``NN-`` ordering prefix of each path segment and the
    ``.md`` extension; the docs site serves docs/ at its root.
    """

    parts = Path(doc).with_suffix("").parts
    if parts[0] != "docs":
        raise ValueError(f"{doc}: learning pages must be under docs/")
    segments = [_NUMBER_PREFIX.sub("", part) for part in parts[1:]]
    if segments[-1] == "index":
        segments.pop()
    return f"{docs_url}/{'/'.join(segments)}"


def _entry_line(entry: dict[str, Any], docs_url: str) -> str:
    return (
        f"- **{entry['title']}**: {entry['about']} "
        f"Video: {_WATCH}{entry['video']} Page: {doc_url(docs_url, entry['doc'])}"
    )


def learning_markdown(learning: dict[str, Any] | None = None) -> str:
    if learning is None:
        return _current_learning_markdown()
    docs_url = learning["docs_url"]
    course, howtos = learning["course"], learning["howtos"]
    lines = [
        "## Learning Lodge: the course and how-to videos",
        "",
        "Send people here when they ask where to start or how to do something. Give the "
        "link to the one lesson or how-to that answers them, not the whole list. Each video "
        "has a docs page with the same steps in writing.",
        "",
        f"### Where to start: {course['title']}",
        "",
        course["about"],
        f"All {len(course['lessons'])} lessons as one video: {_WATCH}{course['full_video']} "
        f"Playlist: {_PLAYLIST}{course['playlist']}",
        "",
        *(_entry_line(lesson, docs_url) for lesson in course["lessons"]),
        "",
        f"### {howtos['title']}",
        "",
        howtos["about"],
        f"All of them on one page: {doc_url(docs_url, howtos['index'])} "
        f"Playlist: {_PLAYLIST}{howtos['playlist']}",
        "",
        *(_entry_line(item, docs_url) for item in howtos["items"]),
    ]
    return "\n".join(lines).rstrip()


def learning_skill_markdown(learning: dict[str, Any] | None = None) -> str:
    """The generated ``lodge_learning`` skill for the in-product agent."""

    return (
        "<!-- Generated from backend/core/agent/platform_guide/learning.json by "
        "scripts/check-platform-guide.py --generate. Do not edit. -->\n\n"
        + learning_markdown(learning)
        + "\n"
    )


def read_learning(path: Path = LEARNING_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _current_learning_markdown() -> str:
    return learning_markdown(read_learning())


def learning_entries(learning: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Every lesson and how-to, by video set (the set names the gate uses)."""

    return {"course": learning["course"]["lessons"], "howtos": learning["howtos"]["items"]}
