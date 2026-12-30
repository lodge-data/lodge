"""The kinds of records an app's open link may give out.

Anyone holding an open link can call the app's read address directly, so what
the app happens to show is no limit on what the link gives out. When an app is
published, this module works out the entity types it reads and stores them with
the publication; an anonymous visitor is then answered for those types only
(``backend.api.public_apps.type_limits``).

The types come from the app's manifest when it declares them
(``{"reads": ["person"]}`` in ``lodge.app.json``), else from its source. The
source is only trusted when every read in it can be followed to a type name. An
app that reads in a way no list of types can describe (a map or network, search,
a list of every type) keeps an unlimited link, and its publisher is told why.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.public_apps.app_data.code_scan import (
    SCANNED_SUFFIXES,
    TYPE_WRAPPER_DEFINITION,
    scan_source_files,
)
from backend.modules.public_apps.tiles import MANIFEST_PATH, InvalidTileManifest

MAX_DECLARED_TYPES = 200
_MAX_TYPE_NAME = 200

#: SDK reads that list records and take the type as an option.
_TYPED_LISTS = frozenset(
    {
        "countEntities",
        "listEntities",
        "listOperationalObjects",
        "queryEntitiesTimeSeriesSummary",
    }
)
#: SDK reads that return the records at the other end of a link.
_LINKED_READS = frozenset(
    {
        "getEntitiesRelationships",
        "listEntityRelationships",
        "listRelationships",
        "traverseRelationships",
    }
)
#: Everything else an app can import that a list of types fully describes: reads by
#: id, search (confined to the types), released files, reads and operations that need
#: a signed-in person, and helpers that read nothing. A name that is not here keeps the
#: link unlimited.
_OTHER_LIMITABLE = frozenset(
    {
        "applyOperation",
        "applyOperationById",
        "approveOperationRun",
        "createEntity",
        "derivedAverage",
        "derivedCompleteness",
        "derivedCount",
        "derivedSum",
        "derivedValue",
        "fetchUrl",
        "getDocumentPage",
        "getEntities",
        "getEntity",
        "getEntitiesTimeSeriesSnapshot",
        "getEntityAvatar",
        "getEntityComputedValues",
        "getEntityDocumentCitations",
        "getEntityLifecycle",
        "getEntityOperations",
        "getEntityTimeSeries",
        "getFileContent",
        "getFileUrl",
        "getMediaUrl",
        "getOperationRunEvents",
        "getPipelineRun",
        "getViewer",
        "holdsKey",
        "listEntityTimeSeries",
        "listEntityTypes",
        "listOperationRuns",
        "listOperationTypes",
        "listPipelineRuns",
        "listPipelineTriggers",
        "lodgeDerivedRef",
        "lodgeRef",
        "lodgeRelationshipRef",
        "markReady",
        "openValueMenu",
        "publishContext",
        "refreshData",
        "rejectOperationRun",
        "relationshipValueRef",
        "requestOperationRunRevision",
        "resolveEntities",
        "resolveIdentifiers",
        "searchEntities",
        "signOut",
        "sources",
        "startPipelineRun",
        "tileVisible",
        "updateOperationRunParameters",
        "updateOperationRunTargetProperties",
        "valueRef",
    }
)
_LIMITABLE = _TYPED_LISTS | _LINKED_READS | _OTHER_LIMITABLE

#: Lodge modules that draw what the app hands them and read no records themselves.
_READS_NO_RECORDS = frozenset({"@lodge/layout", "@lodge/maps"})

_IMPORT = re.compile(
    r"\b(?:import|export)\s+(?P<type>type\s+)?(?P<names>[^;\"'`]*?)\s*\bfrom\s*"
    r"([\"'])(?P<module>[^\"'\n]+)\3"
)
#: Reaching Lodge without the SDK's named functions.
_RAW_ACCESS = re.compile(
    r"\b__lodge\w*|/api/(?:public-apps|ontology|network|assets)/|\bimport\s*\(\s*[\"'`]@lodge|\brequire\s*\(\s*[\"'`]@lodge"
)
_ENTITY_KEYS = r"(?:entityType|relatedEntityType|entity_type|related_entity_type)"
_LINK_KEYS = r"(?:relationshipType|relationship_type)"
_LIST_KEYS = r"(?:entityTypes|entity_types)"
_LINK_LIST_KEYS = r"(?:relationshipTypes|relationship_types)"
_SHOWN_WITH_LINKS = re.compile(r"\b(?:relationshipLimit|related_entities|relatedEntities)\b")
_ANNOTATION = re.compile(r"(?:string|unknown|any|never|null|undefined|keyof|typeof)\b")
_LITERAL_IN_CODE = re.compile(r"([\"'`])([A-Za-z_][\w-]{0,199})\1")


@dataclass(frozen=True)
class ReadLimit:
    """The types an app's open link gives out, or why it gives out every type."""

    types: tuple[str, ...] | None
    #: Why the link is unlimited, as the end of "every record, because ...".
    reason: str | None = None


def declared_reads(source_files: Mapping[str, str]) -> tuple[str, ...] | None:
    """The entity types ``lodge.app.json`` declares under ``reads``; ``None`` when it does not."""

    raw = source_files.get(MANIFEST_PATH)
    if raw is None:
        return None
    try:
        document = json.loads(raw)
    except ValueError as exc:
        raise InvalidTileManifest(f"{MANIFEST_PATH} is not valid JSON.") from exc
    if not isinstance(document, dict) or "reads" not in document:
        return None
    reads = document["reads"]
    if (
        not isinstance(reads, list)
        or len(reads) > MAX_DECLARED_TYPES
        or not all(isinstance(name, str) and 0 < len(name) <= _MAX_TYPE_NAME for name in reads)
    ):
        raise InvalidTileManifest(
            f'"reads" in {MANIFEST_PATH} must be a list of at most {MAX_DECLARED_TYPES} '
            "entity type names."
        )
    return tuple(sorted(set(reads)))


def _masked(source: str) -> str:
    """``source`` with comments and the insides of strings blanked, positions unchanged.

    A quote that does not close on its own line is an apostrophe in text on
    screen, not a string, so it hides nothing after it.
    """

    out = list(source)
    index, size = 0, len(source)

    def blank(start: int, end: int) -> None:
        for position in range(start, end):
            if out[position] != "\n":
                out[position] = " "

    while index < size:
        char = source[index]
        if source.startswith("//", index) and source[index - 1 : index] != ":":
            end = source.find("\n", index)
            end = size if end == -1 else end
            blank(index, end)
            index = end
        elif source.startswith("/*", index):
            end = source.find("*/", index + 2)
            end = size if end == -1 else end + 2
            blank(index, end)
            index = end
        elif char in "\"'`":
            end = index + 1
            while end < size and source[end] != char:
                if source[end] == "\n" and char != "`":
                    break
                end += 2 if source[end] == "\\" else 1
            if end < size and source[end] == char:
                blank(index + 1, end)
                index = end + 1
            else:
                index += 1
        else:
            index += 1
    return "".join(out)


def _closing(masked: str, start: int) -> int:
    """The position after the bracket that closes the one at ``start``."""

    depth = 0
    for position in range(start, len(masked)):
        if masked[position] in "([{":
            depth += 1
        elif masked[position] in ")]}":
            depth -= 1
            if depth == 0:
                return position + 1
    return len(masked)


@dataclass
class _Script:
    path: str
    raw: str
    #: Comments and string contents blanked, and imports and exports by name removed.
    code: str


class _Unlimited(Exception):
    """The source reads in a way a list of types cannot describe; says how."""


def _imported(files: Mapping[str, str]) -> set[str]:
    """The SDK functions the app imports; refuses imports whose use cannot be followed."""

    names: set[str] = set()
    for raw in files.values():
        if _RAW_ACCESS.search(raw):
            raise _Unlimited("it calls Lodge without the SDK's named functions")
        for match in _IMPORT.finditer(raw):
            module = match["module"]
            if not module.startswith("@lodge/") or module in _READS_NO_RECORDS or match["type"]:
                continue
            clause = match["names"]
            listed = re.search(r"\{([^}]*)\}", clause)
            if listed is None or "*" in clause or clause.split("{")[0].strip(" ,\n"):
                raise _Unlimited(f"it imports all of {module}")
            for entry in listed[1].split(","):
                words = entry.split()
                if not words or words[0] == "type":
                    continue
                if len(words) > 1 and words[0] in _TYPED_LISTS | _LINKED_READS:
                    raise _Unlimited(f"it renames {words[0]} when importing it")
                if words[0][:1].isupper():
                    # A TypeScript type, or a component. The ones that draw a map or a
                    # network read whatever they draw.
                    if not words[0].endswith(("Pane", "Map", "Graph", "Network")):
                        continue
                names.add(words[0])
    return names


def _scripts(files: Mapping[str, str]) -> list[_Script]:
    scripts = []
    for path, raw in files.items():
        code = _masked(raw)
        for match in _IMPORT.finditer(raw):
            code = code[: match.start()] + " " * (match.end() - match.start()) + code[match.end() :]
        code = re.sub(r"\bexport\s*\{[^}]*\}", lambda found: " " * len(found[0]), code)
        scripts.append(_Script(path, raw, code))
    return scripts


def _literal_at(script: _Script, position: int) -> tuple[str, int] | None:
    """The whole string literal at ``position`` and where it ends; ``None`` for anything else."""

    if position >= len(script.code) or script.code[position] not in "\"'`":
        return None
    end = script.code.find(script.code[position], position + 1)
    if end == -1:
        return None
    text = script.raw[position + 1 : end]
    after = script.code[end + 1 :].lstrip()[:1]
    if "${" in text or after == "+":
        return None
    return text, end + 1


def _skip_space(code: str, position: int) -> int:
    while position < len(code) and code[position].isspace():
        position += 1
    return position


def _call_argument(code: str, position: int) -> int | None:
    """Where the first argument of the call at ``position`` starts, past ``<Type>`` arguments."""

    position = _skip_space(code, position)
    if code[position : position + 1] == "<":
        depth = 0
        while position < len(code):
            if code[position] == "<":
                depth += 1
            elif code[position] == ">" and code[position - 1] != "=":
                depth -= 1
                if depth == 0:
                    break
            position += 1
        position = _skip_space(code, position + 1)
    if code[position : position + 1] != "(":
        return None
    return _skip_space(code, position + 1)


def _wrappers(scripts: list[_Script]) -> tuple[set[str], list[tuple[_Script, int, int]]]:
    """Helpers that take the type first and are only ever called with a type name.

    Returns the names those calls use, and where in the source each such helper is:
    its own use of the parameter is then accounted for.
    """

    names: set[str] = set()
    bodies: list[tuple[_Script, int, int]] = []
    for script in scripts:
        for definition in TYPE_WRAPPER_DEFINITION.finditer(script.code):
            helper = definition[1] or definition[2]
            calls: set[str] = set()
            followed = True
            for user in scripts:
                for use in re.finditer(rf"(?<![\w$]){re.escape(helper)}(?![\w$])", user.code):
                    if user is script and definition.start() <= use.start() < definition.end():
                        continue
                    argument = _call_argument(user.code, use.end())
                    literal = None if argument is None else _literal_at(user, argument)
                    if literal is None:
                        followed = False
                        break
                    calls.add(literal[0])
            if not followed:
                continue
            parameters = script.code.index("(", definition.start())
            after = _closing(script.code, parameters)
            opening = script.code.find("{", after)
            if opening == -1:
                continue
            bodies.append((script, definition.start(), _closing(script.code, opening)))
            if definition[3] in ("relationshipType", "relationship_type"):
                continue
            names |= calls
    return names, bodies


def _built_at_run_time(
    scripts: list[_Script], keys: str, list_keys: str, bodies: list[tuple[_Script, int, int]]
) -> bool:
    """Whether some read's type is not written as a plain name where the read is made."""

    single = re.compile(rf"(?<![\w$.\"'`]){keys}(?![\w$])")
    several = re.compile(rf"(?<![\w$.\"'`]){list_keys}(?![\w$])")
    for script in scripts:
        code = script.code
        for match in single.finditer(code):
            if any(owner is script and a <= match.start() < b for owner, a, b in bodies):
                continue
            after = _skip_space(code, match.end())
            if code[after : after + 1] == ":":
                value = _skip_space(code, after + 1)
                if _ANNOTATION.match(code, value) or _literal_at(script, value) is not None:
                    continue
                return True
            before = code[: match.start()].rstrip()[-1:]
            if before in "{," and code[after : after + 1] in (",", "}"):
                return True
        for match in several.finditer(code):
            after = _skip_space(code, match.end())
            if code[after : after + 1] != ":":
                before = code[: match.start()].rstrip()[-1:]
                if before in "{," and code[after : after + 1] in (",", "}"):
                    return True
                continue
            value = _skip_space(code, after + 1)
            if _ANNOTATION.match(code, value):
                continue
            if code[value : value + 1] != "[":
                return True
            inside = code[value + 1 : _closing(code, value) - 1]
            if inside.strip(" \n\t,\"'`"):
                return True
    return bool(
        any(re.search(r"[?&](?:related_)?entity_type=\$\{", script.raw) for script in scripts)
    )


def _options_name_a_type(code: str, argument: int) -> bool:
    """Whether the variable passed at ``argument`` is only ever options that name a type.

    It may start from an object that does and be rebuilt from itself for the next page.
    """

    found = re.compile(r"([A-Za-z_$][\w$]*)\s*[,)]").match(code, argument)
    if found is None:
        return False
    name = re.escape(found[1])
    assigned = list(
        re.finditer(rf"(?<![\w$.]){name}(?:\s*:[^=;{{}}\n]{{0,80}})?\s*=(?![=>])\s*", code)
    )
    if not assigned:
        return False
    for assignment in assigned:
        start = assignment.end()
        if code[start : start + 1] != "{":
            return False
        options = code[start : _closing(code, start)]
        if not re.match(rf"\{{\s*\.\.\.{name}\b", options) and not re.search(
            rf"\b{_ENTITY_KEYS}\b", options
        ):
            return False
    return True


def _check_lists_name_a_type(scripts: list[_Script]) -> None:
    for script in scripts:
        for match in re.finditer(rf"(?<![\w$])(?:{'|'.join(sorted(_TYPED_LISTS))})\b", script.code):
            argument = _call_argument(script.code, match.end())
            if argument is None:
                raise _Unlimited(f"{script.path} passes {match[0]} around instead of calling it")
            options = script.code[argument : _closing(script.code, argument)]
            if not options.startswith("{"):
                if not _options_name_a_type(script.code, argument):
                    raise _Unlimited(f"{script.path} builds the options of {match[0]} elsewhere")
                continue
            if "..." in options:
                raise _Unlimited(f"{script.path} spreads options into {match[0]}")
            if not re.search(rf"\b{_ENTITY_KEYS}\b", options):
                raise _Unlimited(f"{script.path} lists records without naming their type")


def _linked_types(
    files: Mapping[str, str],
    scripts: list[_Script],
    bodies: list[tuple[_Script, int, int]],
    used: set[str],
    links: Mapping[str, Iterable[str]],
) -> set[str]:
    """The types at the ends of the links the app reads."""

    # A record, or an object with its state, arrives with whatever is linked to it. Only
    # an app that looks at that part needs the linked types.
    linked = any(_SHOWN_WITH_LINKS.search(script.code) for script in scripts)
    if linked or (
        "getEntity" in used
        and any(re.search(r"\brelationships\b", script.code) for script in scripts)
    ):
        raise _Unlimited("it shows whatever is linked to a record")
    if not used & _LINKED_READS:
        return set()
    names = scan_source_files(files).relationship_types
    if not names or _built_at_run_time(scripts, _LINK_KEYS, _LINK_LIST_KEYS, bodies):
        raise _Unlimited("it follows links without naming which links")
    ends = {end for name in names for end in links.get(name, ())}
    if "*" in ends:
        raise _Unlimited("it follows a link that can lead to any type")
    return ends


def types_read(
    source_files: Mapping[str, str],
    *,
    project_types: Iterable[str],
    links: Mapping[str, Iterable[str]],
) -> ReadLimit:
    """The types the app's source reads. ``links`` maps a link type to the types it joins."""

    declared = declared_reads(source_files)
    if declared is not None:
        return ReadLimit(declared)
    files = {
        path: content
        for path, content in source_files.items()
        if isinstance(content, str) and path.lower().endswith(SCANNED_SUFFIXES)
    }
    try:
        used = _imported(files)
        if unknown := sorted(used - _LIMITABLE):
            raise _Unlimited(f"it uses {', '.join(unknown[:3])}, which can read any record")
        if not used:
            return ReadLimit(())
        scripts = _scripts(files)
        _check_lists_name_a_type(scripts)
        types, bodies = _wrappers(scripts)
        types |= scan_source_files(files).entity_types
        if _built_at_run_time(scripts, _ENTITY_KEYS, _LIST_KEYS, bodies):
            # The name reaches the read through a variable. Every type of the project
            # the code writes out anywhere may be the one, and nothing else can be.
            written = {
                match[2]
                for content in source_files.values()
                if isinstance(content, str)
                for match in _LITERAL_IN_CODE.finditer(content)
            } & set(project_types)
            if not written:
                raise _Unlimited("it builds the names of the types it reads while running")
            types |= written
        types |= _linked_types(files, scripts, bodies, used, links)
        if not types and used & (_TYPED_LISTS | {"getEntities", "resolveEntities"}):
            raise _Unlimited("the types it reads could not be found in its code")
    except _Unlimited as exc:
        return ReadLimit(None, str(exc))
    return ReadLimit(tuple(sorted(types)))


def workspace_read_limit(
    session: Session, *, project_ids: Iterable[object], source_files: Mapping[str, str]
) -> ReadLimit:
    """The limit an app's source gets, against the types its projects define."""

    projects = list(project_ids)
    names = session.exec(
        select(EntityTypeDefinition.name).where(
            col(EntityTypeDefinition.project_id).in_(projects),
            col(EntityTypeDefinition.project_branch_id).is_(None),
        )
    ).all()
    links: dict[str, set[str]] = {}
    for name, start, end in session.exec(
        select(
            RelationshipTypeDefinition.name,
            RelationshipTypeDefinition.from_entity_type,
            RelationshipTypeDefinition.to_entity_type,
        ).where(
            col(RelationshipTypeDefinition.project_id).in_(projects),
            col(RelationshipTypeDefinition.project_branch_id).is_(None),
        )
    ).all():
        links.setdefault(name, set()).update((start, end))
    return types_read(source_files, project_types=names, links=links)


def unlimited_warning(limit: ReadLimit) -> str | None:
    """What the publisher of an open link is told when it gives out every type."""

    if limit.types is not None:
        return None
    return (
        "Anyone with this app's link can read every record in the project, not only what the "
        f"app shows, because {limit.reason}. To limit the link, list the entity types the app "
        f'reads as {{"reads": ["type_name"]}} in {MANIFEST_PATH} and publish again, or require '
        "sign-in."
    )


__all__ = [
    "ReadLimit",
    "declared_reads",
    "types_read",
    "unlimited_warning",
    "workspace_read_limit",
]
