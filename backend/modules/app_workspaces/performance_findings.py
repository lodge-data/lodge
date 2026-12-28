"""Deterministic performance findings for generated app source trees.

Every check here is pure text analysis that runs server-side on every write.
Findings target high-impact latency footguns observed in real apps without
penalizing legitimate usage.
"""

from __future__ import annotations

import re
from typing import Mapping

from backend.modules.app_workspaces.static_analysis_types import SCRIPT_EXTENSIONS, Finding

_LINE_COMMENT = re.compile(r"//[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)

# Direct `refreshData()` inside a `useEffect(...)` body (not deferred inside
# a timer, event listener, or conditional branch).
_USE_EFFECT_CALL = re.compile(r"\buseEffect\s*\(")
_REFRESH_DATA_CALL = re.compile(r"\brefreshData\s*\(")
_DEFERRED_REFRESH_CONTEXT = re.compile(r"\b(?:setInterval|setTimeout|addEventListener|if\s*\()")

# `listEntities({ ... })` with `view: 'full'` / `"full"` and no `fields` key.
_LIST_ENTITIES_CALL = re.compile(r"\blistEntities\s*\(\s*\{")
_VIEW_FULL = re.compile(r"""\bview\s*:\s*['"]full['"]""")
_FIELDS_KEY = re.compile(r"\bfields\b")

# `listOperationalObjects(...)` calls and the expensive response fields they
# hydrate by default.
_LIST_OPERATIONAL_CALL = re.compile(r"\blistOperationalObjects\s*\(")
_OPT_OUT_RELATED = re.compile(r"\bincludeRelated\s*:\s*false\b")
_OPT_OUT_TYPE_COUNTS = re.compile(r"\bincludeTypeCounts\s*:\s*false\b")
_OPT_OUT_LATEST_RUN = re.compile(r"\bincludeLatestRun\s*:\s*false\b")

_USES_RELATED = re.compile(r"\b(?:related_entities|relatedEntities|related_entity_count)\b")
_USES_TYPE_COUNTS = re.compile(r"\b(?:objectTypes|object_types)\b")
_USES_LATEST_RUN = re.compile(
    r"\b(?:latest_operation|latestOperation|open_operation_count|pending_approval_count)\b"
)

# Per-row SDK read fan-out inside `.map(...)` or `for (...)` loops.
_PER_ROW_LOOP = re.compile(r"(?:\.map\s*\(\s*async\b|\bfor\s*(?:await\s*)?\([^)]*\)\s*\{)")
_SINGLE_ENTITY_READ = re.compile(
    r"\b(?:getEntity|getEntityAvatar|getEntityLifecycle|getEntityOperations)\s*\("
)

# An awaited write followed, in the same block of statements, by an awaited reload:
# the person who saved watches the whole app load again before the dialog closes.
_AWAITED_WRITE = re.compile(r"\bawait\s+applyOperation\s*\(")
_AWAITED_RELOAD = re.compile(r"\bawait\s+refreshData\s*\(")
_FUNCTION_START = re.compile(r"\bfunction\b|=>\s*\{")


def _strip_comments(source: str) -> str:
    return _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub(" ", source))


def _balanced_slice(source: str, open_index: int, open_ch: str, close_ch: str) -> str:
    """Return the balanced substring starting at ``open_index`` (inclusive)."""
    depth = 0
    quote: str | None = None
    escaped = False
    for index in range(open_index, len(source)):
        ch = source[index]
        if quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return source[open_index : index + 1]
    return source[open_index:]


def _has_unconditional_mount_refresh(cleaned: str) -> bool:
    for match in _USE_EFFECT_CALL.finditer(cleaned):
        body = _balanced_slice(cleaned, match.end() - 1, "(", ")")
        for call in _REFRESH_DATA_CALL.finditer(body):
            prefix = body[: call.start()]
            # If refreshData() sits inside an `if (...)` branch or a scheduled
            # timer/listener inside the effect, do not flag it as mount-busting.
            recent = prefix[max(0, len(prefix) - 180) :]
            if _DEFERRED_REFRESH_CONTEXT.search(recent):
                continue
            return True
    return False


def _has_full_entities_without_fields(cleaned: str) -> bool:
    for match in _LIST_ENTITIES_CALL.finditer(cleaned):
        obj = _balanced_slice(cleaned, match.end() - 1, "{", "}")
        if _VIEW_FULL.search(obj) and not _FIELDS_KEY.search(obj):
            return True
    return False


def _has_per_row_sdk_read(cleaned: str) -> bool:
    for match in _PER_ROW_LOOP.finditer(cleaned):
        if match.group(0).endswith("{"):
            open_index, open_ch, close_ch = match.end() - 1, "{", "}"
        else:
            open_index = cleaned.find("(", match.start())
            open_ch, close_ch = "(", ")"
        if open_index < 0:
            continue
        block = _balanced_slice(cleaned, open_index, open_ch, close_ch)
        if _SINGLE_ENTITY_READ.search(block):
            return True
    return False


def _write_waits_for_reload(cleaned: str) -> bool:
    for match in _AWAITED_WRITE.finditer(cleaned):
        following = _FUNCTION_START.split(cleaned[match.end() :], maxsplit=1)[0]
        if _AWAITED_RELOAD.search(following):
            return True
    return False


def performance_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """Return advisory findings for patterns that make Lodge apps slow to load."""
    cleaned_scripts = {
        path: _strip_comments(content)
        for path, content in sorted(source_files.items())
        if path.endswith(SCRIPT_EXTENSIONS)
    }
    if not cleaned_scripts:
        return []

    whole_tree = "\n".join(cleaned_scripts.values())
    tree_uses_related = bool(_USES_RELATED.search(whole_tree))
    tree_uses_type_counts = bool(_USES_TYPE_COUNTS.search(whole_tree))
    tree_uses_latest_run = bool(_USES_LATEST_RUN.search(whole_tree))

    findings: list[Finding] = []
    for path, cleaned in cleaned_scripts.items():
        if _has_unconditional_mount_refresh(cleaned):
            findings.append(
                Finding(
                    kind="refresh_on_mount",
                    path=path,
                    message=(
                        "Calling refreshData() unconditionally inside useEffect defeats the "
                        "read cache on every open. Call refreshData() only in an explicit "
                        "refresh handler or periodic poll."
                    ),
                )
            )
        if _has_full_entities_without_fields(cleaned):
            findings.append(
                Finding(
                    kind="full_entities_without_fields",
                    path=path,
                    message=(
                        "listEntities({ view: 'full' }) without fields transfers every property "
                        "on every row. Pass an explicit fields: [...] allowlist or use "
                        "view: 'summary'."
                    ),
                )
            )
        if _has_per_row_sdk_read(cleaned):
            findings.append(
                Finding(
                    kind="per_row_sdk_read",
                    path=path,
                    message=(
                        "Reading one entity per row inside a loop saturates the 8-slot bridge "
                        "queue. Batch reads with getEntities, listEntities, or "
                        "listOperationalObjects instead."
                    ),
                )
            )
        if _write_waits_for_reload(cleaned):
            findings.append(
                Finding(
                    kind="write_waits_for_reload",
                    path=path,
                    message=(
                        "Awaiting refreshData() after applyOperation() makes the person who "
                        "saved wait for the whole app to load again. Show the new state at once, "
                        "put it back if the operation fails, and reload without awaiting it. "
                        "The SDK already clears its read cache after a write."
                    ),
                )
            )
        if _LIST_OPERATIONAL_CALL.search(cleaned):
            missing_opt_outs: list[str] = []
            for match in _LIST_OPERATIONAL_CALL.finditer(cleaned):
                call = _balanced_slice(cleaned, match.end() - 1, "(", ")")
                if not tree_uses_related and not _OPT_OUT_RELATED.search(call):
                    if "includeRelated: false" not in missing_opt_outs:
                        missing_opt_outs.append("includeRelated: false")
                if not tree_uses_type_counts and not _OPT_OUT_TYPE_COUNTS.search(call):
                    if "includeTypeCounts: false" not in missing_opt_outs:
                        missing_opt_outs.append("includeTypeCounts: false")
                if not tree_uses_latest_run and not _OPT_OUT_LATEST_RUN.search(call):
                    if "includeLatestRun: false" not in missing_opt_outs:
                        missing_opt_outs.append("includeLatestRun: false")
            if missing_opt_outs:
                flags = ", ".join(missing_opt_outs)
                findings.append(
                    Finding(
                        kind="overbroad_operational_fetch",
                        path=path,
                        message=(
                            "listOperationalObjects() hydrates related entities, all-type counts, "
                            f"and latest runs unless opted out. Pass {flags} for unused sections, "
                            "or use listEntities({ fields }) if lifecycle state is not needed."
                        ),
                    )
                )
    return findings


__all__ = ["performance_findings"]
