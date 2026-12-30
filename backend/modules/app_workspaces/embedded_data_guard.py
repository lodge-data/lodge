"""Detect and refuse hardcoded domain datasets and media dumps inside app source files.

App ``source_files`` are UI code, not a database. External automations and coding
agents can otherwise stuff scraped listings, directories, articles, or base64
image maps into ``.ts`` / ``.json`` source files and repeatedly republish the
app instead of writing ontology entities (or mapped data tables).

This module runs pure Python text/JSON analysis with zero external processes:
- ``embedded_data_findings(source_files)`` emits ``Finding`` objects for
  ``static_analysis.analyze_sources`` across the whole tree (including legacy files).
- ``check_changed_embedded_data(before, after)`` raises ``ValueError`` (HTTP 422
  on API/MCP writes and an actionable error for in-app agents) whenever a new or
  modified file introduces or updates embedded domain data, while allowing
  unrelated edits to legacy apps and deletion/migration of legacy data files.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath

from backend.modules.app_workspaces.static_analysis_types import SCRIPT_EXTENSIONS, Finding

EMBEDDED_DATA_KINDS = frozenset(
    {"embedded_json_data", "embedded_media_blob", "embedded_record_array"}
)
_JSON_UNCONDITIONAL_MAX_BYTES = 24 * 1024
_JSON_STRUCTURED_MAX_BYTES = 8 * 1024
_JSON_MIN_OBJECT_LIST = 5
_JSON_MIN_MAP_KEYS = 10

_MEDIA_URI_RE = re.compile(
    r"""data:(?:image|audio|video|application/pdf)/[a-z0-9.+-]+(?:;[a-z0-9=+-]+)*,[^"'`\s)]*""",
    re.IGNORECASE,
)
_MEDIA_HARD_URI_COUNT = 8
_MEDIA_MULTI_MIN_URIS = 3
_MEDIA_MULTI_MIN_BYTES = 12 * 1024
_MEDIA_MAX_TOTAL_BYTES = 128 * 1024

_EXECUTABLE_OBJECT_RE = re.compile(r"=>|\bfunction\b|<[A-Za-z][A-Za-z0-9._-]*[\s/>]")

_ARRAY_LARGE_MIN_OBJECTS = 5
_ARRAY_LARGE_MIN_SHARED_KEYS = 4
_ARRAY_LARGE_MIN_BYTES = 6 * 1024

# Every key in quotes is how a script writes data out, not how UI code is typed.
_QUOTED_KEYS_MIN_SHARE = 0.9

_ARRAY_DOMAIN_MIN_OBJECTS = 10
_ARRAY_DOMAIN_MIN_SHARED_KEYS = 4
_UI_CONFIG_MAX_BYTES = 12 * 1024

_QUOTED_KEY_RE = re.compile(r"""["']\s*:""")
_BARE_KEY_RE = re.compile(r"[\w$]\s*:")
_KEY_IDENT_RE = re.compile(r"^[A-Za-z_][\w$-]{0,63}$")

_ALLOWED_CONFIG_JSON_NAMES = frozenset({"package.json", "tsconfig.json"})

_UI_CONFIG_KEYS = frozenset(
    {
        "id",
        "key",
        "value",
        "label",
        "name",
        "title",
        "subtitle",
        "icon",
        "color",
        "tone",
        "variant",
        "classname",
        "href",
        "path",
        "route",
        "tab",
        "group",
        "order",
        "hidden",
        "disabled",
        "width",
        "align",
        "format",
        "type",
        "kind",
        "unit",
        "placeholder",
        "shortcut",
    }
)

_DOMAIN_RECORD_KEYS = frozenset(
    {
        "url",
        "href_url",
        "application_url",
        "source_url",
        "sourceurl",
        "website",
        "email",
        "phone",
        "location",
        "address",
        "city",
        "state",
        "organization",
        "company",
        "employer",
        "school",
        "institution",
        "summary",
        "description",
        "bio",
        "body",
        "content",
        "excerpt",
        "posted_date",
        "posteddate",
        "published_at",
        "publishedat",
        "date",
        "pay",
        "salary",
        "compensation",
        "price",
        "amount",
        "revenue",
        "image",
        "image_url",
        "imageurl",
        "photo",
        "avatar",
        "headshot",
        "thumbnail",
        "author",
        "headline",
        "role",
        "position",
        "status",
        "consent_status",
        "consentstatus",
        "grad_year",
        "gradyear",
        "class_year",
        "classyear",
        "major",
        "sport",
        "team",
        "sector",
        "category",
        "lat",
        "lng",
        "latitude",
        "longitude",
        "notes",
        "note",
        "source",
    }
)

_REMEDIATION = (
    "App source files are UI code, not a data store. Store domain records as "
    "ontology entities (or mapped data tables) and load them via @lodge/sdk "
    "(listEntities / listRelationships / getEntities); store record images in "
    "entity image properties or AssetAvatar instead of bundling them into source_files."
)


def _is_config_json(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return name in _ALLOWED_CONFIG_JSON_NAMES or (
        name.startswith("tsconfig.") and name.endswith(".json")
    )


def _shared_keys(key_sets: list[set[str]]) -> set[str]:
    if not key_sets:
        return set()
    counts: Counter[str] = Counter()
    for keys in key_sets:
        counts.update(keys)
    threshold = max(2, int(len(key_sets) * 0.6 + 0.9999))
    return {key for key, count in counts.items() if count >= threshold}


def _is_domain_record_collection(
    object_count: int, shared: set[str], raw_bytes: int, *, written_by_script: bool = False
) -> bool:
    if object_count < _ARRAY_LARGE_MIN_OBJECTS or len(shared) < _ARRAY_LARGE_MIN_SHARED_KEYS:
        return False
    lowered = {key.lower() for key in shared}
    if lowered <= _UI_CONFIG_KEYS and raw_bytes < _UI_CONFIG_MAX_BYTES:
        return False
    if raw_bytes >= _ARRAY_LARGE_MIN_BYTES or written_by_script:
        return True
    if object_count >= _ARRAY_DOMAIN_MIN_OBJECTS and bool(lowered & _DOMAIN_RECORD_KEYS):
        return True
    return False


def _scan_json_file(path: str, content: str) -> Finding | None:
    if _is_config_json(path):
        return None
    size = len(content.encode("utf-8"))
    if size > _JSON_UNCONDITIONAL_MAX_BYTES:
        return Finding(
            kind="embedded_json_data",
            path=path,
            message=(
                f"{path} embeds {size / 1024:.1f} KB of JSON data directly in app source. "
                f"{_REMEDIATION}"
            ),
        )
    try:
        parsed = json.loads(content)
    except ValueError:
        return None
    if isinstance(parsed, list):
        obj_items = [item for item in parsed if isinstance(item, dict)]
        if len(obj_items) >= _JSON_MIN_OBJECT_LIST and size > _JSON_STRUCTURED_MAX_BYTES:
            return Finding(
                kind="embedded_json_data",
                path=path,
                message=(
                    f"{path} embeds {len(obj_items)} JSON records ({size / 1024:.1f} KB) "
                    f"directly in app source. {_REMEDIATION}"
                ),
            )
        shared = _shared_keys([set(item.keys()) for item in obj_items])
        if _is_domain_record_collection(len(obj_items), shared, size):
            return Finding(
                kind="embedded_json_data",
                path=path,
                message=(
                    f"{path} embeds {len(obj_items)} structured JSON records directly in app "
                    f"source. {_REMEDIATION}"
                ),
            )
    elif (
        isinstance(parsed, dict)
        and len(parsed) >= _JSON_MIN_MAP_KEYS
        and size > _JSON_STRUCTURED_MAX_BYTES
    ):
        return Finding(
            kind="embedded_json_data",
            path=path,
            message=(
                f"{path} embeds a {len(parsed)}-entry JSON data map ({size / 1024:.1f} KB) "
                f"directly in app source. {_REMEDIATION}"
            ),
        )
    return None


def _scan_media_blobs(path: str, content: str) -> Finding | None:
    if "data:" not in content:
        return None
    matches = _MEDIA_URI_RE.findall(content)
    if not matches:
        return None
    total_bytes = sum(len(m.encode("utf-8")) for m in matches)
    multi_dump = len(matches) >= _MEDIA_MULTI_MIN_URIS and total_bytes >= _MEDIA_MULTI_MIN_BYTES
    if len(matches) >= _MEDIA_HARD_URI_COUNT or multi_dump or total_bytes > _MEDIA_MAX_TOTAL_BYTES:
        return Finding(
            kind="embedded_media_blob",
            path=path,
            message=(
                f"{path} embeds {len(matches)} inline media data URI(s) "
                f"({total_bytes / 1024:.1f} KB) in app source. {_REMEDIATION}"
            ),
        )
    return None


def _strip_comments_and_strings(text: str) -> str:
    """Replace string/comment interiors with spaces while keeping byte positions aligned."""
    out = list(text)
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            out[i] = " "
            out[i + 1] = " "
            i += 2
            while i < n and text[i] != "\n":
                out[i] = " "
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out[i] = " "
            out[i + 1] = " "
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    out[i] = " "
                    out[i + 1] = " "
                    i += 2
                    break
                if text[i] != "\n":
                    out[i] = " "
                i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    out[i] = " "
                    out[i + 1] = " "
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                if c != "\n":
                    out[i] = " "
                i += 1
            continue
        i += 1
    return "".join(out)


def _top_level_object_keys(raw_obj: str, masked_obj: str) -> set[str]:
    """Extract property keys at depth 1 inside a single ``{ ... }`` object literal."""
    keys: set[str] = set()
    depth = 0
    for idx, masked_ch in enumerate(masked_obj):
        if masked_ch in ("{", "[", "("):
            depth += 1
            continue
        if masked_ch in ("}", "]", ")"):
            depth -= 1
            continue
        if depth != 1 or masked_ch != ":":
            continue
        end = idx - 1
        while end >= 0 and raw_obj[end].isspace():
            end -= 1
        if end < 0:
            continue
        if raw_obj[end] in ('"', "'"):
            quote = raw_obj[end]
            start = end - 1
            while start >= 0 and raw_obj[start] != quote:
                start -= 1
            if start >= 0:
                candidate = raw_obj[start + 1 : end]
                if _KEY_IDENT_RE.match(candidate):
                    keys.add(candidate)
        else:
            start = end
            while start >= 0 and (raw_obj[start].isalnum() or raw_obj[start] in ("_", "$")):
                start -= 1
            candidate = raw_obj[start + 1 : end + 1]
            if _KEY_IDENT_RE.match(candidate):
                keys.add(candidate)
    return keys


def _keys_are_quoted(masked_array: str) -> bool:
    """Whether an array literal is pasted JSON, such as a table a script generates."""
    quoted = len(_QUOTED_KEY_RE.findall(masked_array))
    bare = len(_BARE_KEY_RE.findall(masked_array))
    return quoted > 0 and quoted >= _QUOTED_KEYS_MIN_SHARE * (quoted + bare)


def _scan_script_record_arrays(path: str, content: str) -> Finding | None:
    if "[" not in content or "{" not in content:
        return None
    masked = _strip_comments_and_strings(content)
    # Track balanced [...] frames and their direct {...} object-literal spans.
    stack: list[tuple[str, int, list[tuple[int, int]]]] = []
    worst: tuple[int, int] | None = None  # (object_count, byte_size)
    for idx, ch in enumerate(masked):
        if ch == "[":
            stack.append(("[", idx, []))
        elif ch == "{":
            stack.append(("{", idx, []))
        elif ch == "}":
            if stack and stack[-1][0] == "{":
                _, start, _ = stack.pop()
                if stack and stack[-1][0] == "[":
                    stack[-1][2].append((start, idx + 1))
        elif ch == "]":
            if stack and stack[-1][0] == "[":
                _, start, obj_spans = stack.pop()
                if len(obj_spans) < _ARRAY_LARGE_MIN_OBJECTS:
                    continue
                executable_count = sum(
                    1 for s, e in obj_spans if _EXECUTABLE_OBJECT_RE.search(masked[s:e])
                )
                if executable_count * 5 >= len(obj_spans) * 2:
                    continue
                array_bytes = len(content[start : idx + 1].encode("utf-8"))
                key_sets = [_top_level_object_keys(content[s:e], masked[s:e]) for s, e in obj_spans]
                shared = _shared_keys(key_sets)
                if _is_domain_record_collection(
                    len(obj_spans),
                    shared,
                    array_bytes,
                    written_by_script=_keys_are_quoted(masked[start : idx + 1]),
                ):
                    candidate = (len(obj_spans), array_bytes)
                    if worst is None or candidate[1] > worst[1]:
                        worst = candidate
    if worst is None:
        return None
    count, raw_bytes = worst
    return Finding(
        kind="embedded_record_array",
        path=path,
        message=(
            f"{path} embeds an array of {count} hardcoded data records "
            f"({raw_bytes / 1024:.1f} KB) directly in app source. {_REMEDIATION}"
        ),
    )


def _file_findings(path: str, content: str) -> list[Finding]:
    findings: list[Finding] = []
    lower = path.lower()
    if lower.endswith(".json"):
        if finding := _scan_json_file(path, content):
            findings.append(finding)
    elif lower.endswith(SCRIPT_EXTENSIONS):
        if finding := _scan_script_record_arrays(path, content):
            findings.append(finding)
    if finding := _scan_media_blobs(path, content):
        findings.append(finding)
    return findings


def embedded_data_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """Return every embedded-data finding across the app's source files."""
    findings: list[Finding] = []
    for path in sorted(source_files):
        content = source_files[path]
        if isinstance(content, str):
            findings.extend(_file_findings(path, content))
    return findings


def embedded_data_notice(findings: Iterable[Finding]) -> str | None:
    """What the writer of an app that still holds hardcoded data must do; ``None`` without any.

    A write that adds such data is refused. A file from before that rule only shows up as
    a finding, so this says outright that it has to move, and how to move it whole.
    """

    paths = list(dict.fromkeys(f.path for f in findings if f.kind in EMBEDDED_DATA_KINDS))
    if not paths:
        return None
    shown = ", ".join(paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")
    return (
        f"This app has data hardcoded in its source files: {shown}. That is not allowed and must "
        "be fixed: tell the person, and move it into Lodge before other work on these screens. "
        "For each file, save every record as an ontology entity, check that Lodge holds as many "
        "records as the file does, change the screen to read them with @lodge/sdk, and only then "
        "delete the file. Never replace the list with a shorter one: what the screen showed "
        "before must still be there after."
    )


def check_changed_embedded_data(
    before: Mapping[str, str] | None,
    after: Mapping[str, str],
) -> None:
    """Refuse writes that add or modify files containing embedded domain data or media dumps.

    Unchanged legacy files are not blocked so existing apps can still receive
    code fixes or have legacy data files deleted during migration to ontology objects.
    """
    prior = before or {}
    violations: list[Finding] = []
    for path in sorted(after):
        content = after[path]
        if not isinstance(content, str):
            continue
        if prior.get(path) == content:
            continue
        violations.extend(_file_findings(path, content))
    if violations:
        summary = " ".join(f.message for f in violations[:3])
        extra = f" (+{len(violations) - 3} more embedded-data files)" if len(violations) > 3 else ""
        raise ValueError(f"Embedded data in app source refused: {summary}{extra}")


__all__ = [
    "EMBEDDED_DATA_KINDS",
    "check_changed_embedded_data",
    "embedded_data_findings",
    "embedded_data_notice",
]
