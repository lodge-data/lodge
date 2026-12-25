"""Agent skills: on-demand, resource-rich task and deliverable playbooks.

A skill is an on-disk *package* (under ``packages/<name>/``) — a router
``SKILL.md``, a ``manifest.json``, progressively-loaded task docs, and optional
importable helper ``scripts/`` — for executing one repeatable kind of work to a
high bar. This is distinct from a workspace capability (the operating manual
for a workspace's live tools); skills key off the requested work and cut across
whichever tools perform it.

Loading is on demand, mirroring "cat SKILL.md": the system prompt carries a
one-line index, and the ``load_skill`` tool returns the router (and stages
the helper scripts into the run_python sandbox) or a specific deeper doc.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

_PACKAGES_DIR = Path(__file__).parent / "packages"


@dataclass(frozen=True)
class SkillPackage:
    name: str
    title: str
    deliverable_kinds: tuple[str, ...]
    when_to_use: str
    scripts_module: str | None
    docs: tuple[str, ...]
    # Tools the playbook instructs the agent to call. A skill is loaded
    # lazily and most tools are deferred until routed, so a router can
    # name a tool that is not in the agent's callable list and nothing
    # connects the two. Declaring them lets load_skill say which tools to
    # pull in, and lets a test prove the names are real.
    tools: tuple[str, ...]
    path: Path


def _discover() -> dict[str, SkillPackage]:
    packages: dict[str, SkillPackage] = {}
    if not _PACKAGES_DIR.is_dir():
        return packages
    for entry in sorted(_PACKAGES_DIR.iterdir()):
        manifest = entry / "manifest.json"
        if not entry.is_dir() or not manifest.is_file():
            continue
        try:
            meta = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = str(meta.get("name") or entry.name).strip().lower()
        has_scripts = (entry / "scripts" / "__init__.py").is_file()
        kinds = tuple(str(k).strip().lower() for k in meta.get("deliverable_kinds", []))
        scripts_module = (
            str(meta["scripts_module"])
            if has_scripts and meta.get("scripts_module")
            else None
        )
        packages[name] = SkillPackage(
            name=name,
            title=str(meta.get("title") or name),
            deliverable_kinds=kinds,
            when_to_use=str(meta.get("when_to_use") or ""),
            scripts_module=scripts_module,
            docs=tuple(str(d) for d in meta.get("docs", [])),
            tools=tuple(str(t).strip() for t in meta.get("tools", []) if str(t).strip()),
            path=entry,
        )
    return packages


_SKILLS = _discover()


def get_skill(name: str) -> SkillPackage | None:
    if not isinstance(name, str):
        return None
    return _SKILLS.get(name.strip().lower())


def skill_names() -> list[str]:
    return list(_SKILLS.keys())


def skills_index_text() -> str:
    if not _SKILLS:
        return ""
    lines = [
        "Agent skills — load the matching playbook with load_skill BEFORE "
        "performing that work, then follow it:"
    ]
    for skill in _SKILLS.values():
        # deliverable_kinds are the phrasings an operator actually uses
        # ("deduplication", "merge duplicates"), while when_to_use is
        # written in the system's own vocabulary. Surfacing both is what
        # lets a request match a skill it never names directly.
        also = f" Also: {', '.join(skill.deliverable_kinds)}." if skill.deliverable_kinds else ""
        lines.append(
            f'- {skill.name}: {skill.when_to_use}.{also} (load_skill name="{skill.name}")'
        )
    return "\n".join(lines)


def read_skill_md(skill: SkillPackage) -> str:
    md = skill.path / "SKILL.md"
    return md.read_text(encoding="utf-8") if md.is_file() else ""


def read_skill_doc(skill: SkillPackage, rel_path: str) -> str | None:
    """Return a deeper doc's content, refusing path escapes outside the skill."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None
    candidate = (skill.path / rel_path).resolve()
    root = skill.path.resolve()
    if root != candidate and root not in candidate.parents:
        return None
    if not candidate.is_file():
        return None
    return candidate.read_text(encoding="utf-8")


__all__ = [
    "SkillPackage",
    "get_skill",
    "skill_names",
    "skills_index_text",
    "read_skill_md",
    "read_skill_doc",
]
