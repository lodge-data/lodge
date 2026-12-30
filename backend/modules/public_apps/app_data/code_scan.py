"""The ontology names an app's code mentions.

Apps read the ontology through ``@lodge/sdk``, whose reads name types in an
options object (``entityType: "player"``, ``relationshipTypes: ["plays_for"]``)
and properties in ``fields``, ``prop``, ``relatedProp``, ``snapshotFields`` and
``orderBy``. The same keys survive minification as object keys, so the compiled
bundle and the workspace source are scanned with the same patterns. Raw HTTP
reads spell them ``entity_type`` / ``relationship_type``, which are scanned too.

A name built at run time (a variable, a template with ``${}``) is not a literal
and cannot be found here; the recorded reads of the published app catch those.
"""

from __future__ import annotations

import gzip
import io
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from backend.models.workspaces.app_type_reads import READ_NAME_MAX_LENGTH

#: Source files scanned; assets, styles and data files name no reads.
SCANNED_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
#: A compiled bundle is at most 20 MB; its decompressed size is bounded the same way.
MAX_SCANNED_BYTES = 64 * 1024 * 1024

_QUOTE = r"([\"'`])"
_LITERAL = r"([^\"'`\n$]{1,%d})" % READ_NAME_MAX_LENGTH

_ENTITY_TYPE = re.compile(
    r"\b(?:entityType|relatedEntityType|entity_type|related_entity_type)\s*:\s*"
    + _QUOTE
    + _LITERAL
    + r"\1"
)
_RELATIONSHIP_TYPE = re.compile(
    r"\b(?:relationshipType|relationship_type)\s*:\s*" + _QUOTE + _LITERAL + r"\1"
)
_ENTITY_TYPE_LIST = re.compile(r"\b(?:entityTypes|entity_types)\s*:\s*\[([^\]]{0,4000})\]")
_RELATIONSHIP_TYPE_LIST = re.compile(
    r"\b(?:relationshipTypes|relationship_types)\s*:\s*\[([^\]]{0,4000})\]"
)
_PROPERTY_LIST = re.compile(
    r"\b(?:fields|prop|relatedProp|related_prop|snapshotFields|snapshot_fields)\s*:\s*"
    r"\[([^\]]{0,8000})\]"
)
_ORDER_BY = re.compile(r"\b(?:orderBy|order_by)\s*:\s*" + _QUOTE + _LITERAL + r"\1")
_QUERY_TYPE = re.compile(
    r"[?&](entity_type|related_entity_type|relationship_type)=([A-Za-z_][A-Za-z0-9_]{0,199})"
)
_LIST_ITEM = re.compile(_QUOTE + _LITERAL + r"\1")
TYPE_WRAPPER_DEFINITION = re.compile(
    r"\b(?:(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]{0,120}>)?\s*\("
    r"|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:<[^>]{0,120}>)?\s*\()"
    r"\s*(entityType|entity_type|relatedEntityType|related_entity_type"
    r"|relationshipType|relationship_type)\b"
)
_ENTITY_PARAM_NAMES = frozenset(
    {"entityType", "entity_type", "relatedEntityType", "related_entity_type"}
)


@dataclass
class CodeNames:
    """What the code names: types by kind, and property names of any type."""

    entity_types: set[str] = field(default_factory=set)
    relationship_types: set[str] = field(default_factory=set)
    properties: set[str] = field(default_factory=set)

    def update(self, other: CodeNames) -> None:
        self.entity_types |= other.entity_types
        self.relationship_types |= other.relationship_types
        self.properties |= other.properties


def _clean(name: str) -> str | None:
    name = name.strip()
    return name or None


def _list_items(body: str) -> Iterable[str]:
    for match in _LIST_ITEM.finditer(body):
        name = _clean(match.group(2))
        if name is not None:
            yield name


def _property_key(raw: str) -> str | None:
    """``prop`` entries are ``key:op[:value]``; ``orderBy`` is ``key[:dir]``."""
    return _clean(raw.split(":", 1)[0])


def _wrapper_kinds(text: str) -> dict[str, str]:
    """Map helper function names whose first param is an entity/relationship type to their kind."""
    wrappers: dict[str, str] = {}
    for match in TYPE_WRAPPER_DEFINITION.finditer(text):
        fn_name = match.group(1) or match.group(2)
        param = match.group(3)
        if fn_name:
            wrappers[fn_name] = "entity" if param in _ENTITY_PARAM_NAMES else "relationship"
    return wrappers


def _scan_wrapper_calls(text: str, wrappers: Mapping[str, str], names: CodeNames) -> None:
    if not wrappers:
        return
    pattern = re.compile(
        r"\b("
        + "|".join(re.escape(name) for name in sorted(wrappers))
        + r")\s*\(\s*"
        + _QUOTE
        + _LITERAL
        + r"\2"
    )
    for match in pattern.finditer(text):
        kind = wrappers[match.group(1)]
        if (value := _clean(match.group(3))) is not None:
            target = names.entity_types if kind == "entity" else names.relationship_types
            target.add(value)


def scan_text(text: str) -> CodeNames:
    names = CodeNames()
    for match in _ENTITY_TYPE.finditer(text):
        if (name := _clean(match.group(2))) is not None:
            names.entity_types.add(name)
    for match in _RELATIONSHIP_TYPE.finditer(text):
        if (name := _clean(match.group(2))) is not None:
            names.relationship_types.add(name)
    for match in _ENTITY_TYPE_LIST.finditer(text):
        names.entity_types.update(_list_items(match.group(1)))
    for match in _RELATIONSHIP_TYPE_LIST.finditer(text):
        names.relationship_types.update(_list_items(match.group(1)))
    for match in _PROPERTY_LIST.finditer(text):
        for item in _list_items(match.group(1)):
            if (key := _property_key(item)) is not None:
                names.properties.add(key)
    for match in _ORDER_BY.finditer(text):
        if (key := _property_key(match.group(2))) is not None:
            names.properties.add(key)
    for match in _QUERY_TYPE.finditer(text):
        target = (
            names.relationship_types
            if match.group(1) == "relationship_type"
            else names.entity_types
        )
        target.add(match.group(2))
    _scan_wrapper_calls(text, _wrapper_kinds(text), names)
    return names


def scan_source_files(files: Mapping[str, str]) -> CodeNames:
    names = CodeNames()
    wrappers: dict[str, str] = {}
    scripts: list[str] = []
    for path, content in files.items():
        if path.lower().endswith(SCANNED_SUFFIXES) and isinstance(content, str):
            scripts.append(content)
            names.update(scan_text(content))
            wrappers.update(_wrapper_kinds(content))
    if wrappers:
        for content in scripts:
            _scan_wrapper_calls(content, wrappers, names)
    return names


class BundleTooLarge(ValueError):
    """The bundle decompresses past ``MAX_SCANNED_BYTES``."""


def scan_bundle(gzip_body: bytes) -> CodeNames:
    """Scan a published bundle, refusing one that decompresses past the bound."""
    with gzip.GzipFile(fileobj=io.BytesIO(gzip_body)) as stream:
        raw = stream.read(MAX_SCANNED_BYTES + 1)
    if len(raw) > MAX_SCANNED_BYTES:
        raise BundleTooLarge("bundle decompresses past the scan bound")
    return scan_text(raw.decode("utf-8", errors="replace"))


__all__ = [
    "BundleTooLarge",
    "CodeNames",
    "TYPE_WRAPPER_DEFINITION",
    "scan_bundle",
    "scan_source_files",
    "scan_text",
]
