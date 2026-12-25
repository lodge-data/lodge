"""Normalize SysML v2 standard-JSON elements into table rows.

Input is the element shape the Systems Modeling API returns and the pilot
implementation exports: objects carrying ``@id`` and ``@type`` with
references written as ``{"@id": ...}``. Older servers wrap each element as
``{"identity": {"@id": ...}, "payload": {...}}``; that wrapper is unwrapped.

Three row sets come out:

``elements``
    One row per element, whatever its ``@type``. The element's complete JSON
    is kept in ``properties_json`` so nothing the model said is lost.

``relationships``
    One row per (source, target) pair: every Relationship element, every
    element that names the things it relates (satisfy, connections,
    dependencies), plus an ``Ownership`` row from each non-relationship
    element's owner. ``relationship_kind`` buckets the type for traceability
    queries (satisfy, verify, typing, ...).

``issues``
    Anything that cannot become an element (not an object, no id, a repeated
    id) and elements kept despite a defect (no ``@type``). Nothing is dropped
    without a row here.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ID_KEYS = ("@id", "elementId", "identifier")
_OWNER_KEYS = ("owner", "owningNamespace", "owningRelatedElement")
_BODY_TYPES = ("Comment", "Documentation", "TextualRepresentation")

#: Role pairs a relationship-like element may name its ends with when it has
#: no ``source``/``target``: ``(source roles, target roles, owner_is_source)``.
#: A pair applies only when the element has a value for a source role and a
#: target role, except where ``owner_is_source`` makes the owning element the
#: implicit source (a ``satisfy`` is declared inside what satisfies). Requiring
#: both sides keeps a PartUsage's derived ``type`` list from reading as typing.
_ROLE_PAIRS: tuple[tuple[tuple[str, ...], tuple[str, ...], bool], ...] = (
    (("typedFeature",), ("type",), False),
    (("subclassifier",), ("superclassifier",), False),
    (("specific",), ("general",), False),
    (("subsettingFeature",), ("subsettedFeature",), False),
    (("redefiningFeature",), ("redefinedFeature",), False),
    (("referencingFeature",), ("referencedFeature",), False),
    (("conjugatedType",), ("originalType",), False),
    (("client",), ("supplier",), False),
    (("satisfyingFeature",), ("satisfiedRequirement",), True),
    (("membershipOwningNamespace",), ("memberElement",), False),
    (("owningRelatedElement",), ("ownedRelatedElement",), False),
)

#: Ordered substring buckets over ``@type``; the first match wins.
_KIND_RULES: tuple[tuple[str, str], ...] = (
    ("satisfy", "satisfy"),
    ("verif", "verify"),
    ("featuretyping", "typing"),
    ("redefinition", "redefinition"),
    ("subsetting", "subsetting"),
    ("specialization", "specialization"),
    ("subclassification", "specialization"),
    ("conjugation", "specialization"),
    ("membership", "membership"),
    ("allocation", "allocation"),
    ("dependency", "dependency"),
    ("connect", "connection"),
    ("flow", "connection"),
    ("succession", "connection"),
    ("binding", "connection"),
    ("interface", "connection"),
)


@dataclass(frozen=True)
class SourceLocator:
    """Where a model came from; stamped on every row for provenance."""

    source_kind: str  # "api" or "file"
    locator: str  # server+project+commit, or the file name
    project_id: str
    commit_id: str

    def key(self, *parts: str) -> str:
        return ":".join((self.commit_id, *parts))

    def provenance(self) -> dict[str, str]:
        return {
            "source_locator": self.locator,
            "source_kind": self.source_kind,
            "project_id": self.project_id,
            "commit_id": self.commit_id,
        }


@dataclass
class NormalizedModel:
    elements: list[dict[str, Any]] = field(default_factory=list)
    relationships: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)


def refs(value: Any) -> list[str]:
    """Ids from a reference, a list of references, or bare id strings."""

    if isinstance(value, dict):
        ident = value.get("@id")
        return [ident] if isinstance(ident, str) and ident else []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            out.extend(refs(item))
        return out
    return []


def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value else None


def relationship_kind(type_name: Optional[str]) -> str:
    lowered = (type_name or "").lower()
    for needle, kind in _KIND_RULES:
        if needle in lowered:
            return kind
    return "other"


def _unwrap(item: dict[str, Any]) -> dict[str, Any]:
    """The element inside the legacy ``identity``/``payload`` wrapper, if any."""

    payload = item.get("payload")
    if isinstance(payload, dict) and ("identity" in item or "@type" in payload):
        element = dict(payload)
        if not _element_id(element):
            identity = refs(item.get("identity"))
            if identity:
                element["@id"] = identity[0]
        return element
    return item


def _element_id(element: dict[str, Any]) -> Optional[str]:
    for key in _ID_KEYS:
        ident = _text(element.get(key))
        if ident:
            return ident
    return None


def _name_of(element: dict[str, Any]) -> Optional[str]:
    return _text(element.get("declaredName")) or _text(element.get("name"))


def _owner_of(element: dict[str, Any]) -> Optional[str]:
    for key in _OWNER_KEYS:
        found = refs(element.get(key))
        if found:
            return found[0]
    return None


def _quote(name: str) -> str:
    return name if _IDENTIFIER.fullmatch(name) else "'" + name.replace("'", "\\'") + "'"


def _qualified_names(by_id: dict[str, dict[str, Any]]) -> dict[str, Optional[str]]:
    """``A::B::C`` per element, or None when the chain is not fully named.

    A server-provided ``qualifiedName`` wins. Otherwise every link up to a
    root owner must be present in the dataset and named, which is the SysML
    rule for the derived name; a chain that leaves the dataset, passes an
    unnamed element, or loops yields None rather than a guess.
    """

    memo: dict[str, Optional[str]] = {}
    for start in by_id:
        chain: list[str] = []
        seen: set[str] = set()
        current = start
        base: Optional[str] = None
        ok = True
        while True:
            if current in memo:
                base = memo[current]
                ok = base is not None
                break
            element = by_id.get(current)
            if element is None or current in seen:
                ok = False
                break
            seen.add(current)
            given = _text(element.get("qualifiedName"))
            if given:
                memo[current] = base = given
                break
            chain.append(current)
            owner = _owner_of(element)
            if owner is None:
                break
            current = owner
        for node in reversed(chain):
            name = _name_of(by_id[node])
            if not ok or name is None:
                memo[node] = None
                ok = False
                continue
            base = _quote(name) if base is None else f"{base}::{_quote(name)}"
            memo[node] = base
    return memo


def _documentation(by_id: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Documentation text per element id, from its Documentation members."""

    doc_ids: dict[str, list[str]] = {}

    def attach(owner: str, doc: str) -> None:
        bucket = doc_ids.setdefault(owner, [])
        if doc not in bucket:
            bucket.append(doc)

    for ident, element in by_id.items():
        for doc in refs(element.get("documentation")):
            attach(ident, doc)
        if element.get("@type") == "Documentation":
            owner = _owner_of(element)
            if owner:
                attach(owner, ident)
    text: dict[str, str] = {}
    for owner, docs in doc_ids.items():
        bodies = [body for doc in docs if doc in by_id and (body := _text(by_id[doc].get("body")))]
        if bodies:
            text[owner] = "\n\n".join(bodies)
    return text


def _ends(element: dict[str, Any], owner: Optional[str]) -> list[tuple[str, str]]:
    """The (source, target) id pairs this element relates."""

    sources, targets = refs(element.get("source")), refs(element.get("target"))
    if sources and targets:
        return [(s, t) for s in sources for t in targets]
    for source_roles, target_roles, owner_is_source in _ROLE_PAIRS:
        role_targets = [i for key in target_roles for i in refs(element.get(key))]
        role_sources = [i for key in source_roles for i in refs(element.get(key))]
        if not role_sources and owner_is_source and owner:
            role_sources = [owner]
        if role_sources and role_targets:
            return [(s, t) for s in role_sources for t in role_targets]
    related = refs(element.get("relatedElement"))
    if len(related) >= 2:
        return [(related[0], t) for t in related[1:]]
    return []


def _issue(
    locator: SourceLocator,
    *,
    index: int,
    severity: str,
    reason: str,
    element_id: Optional[str],
    raw: Any,
) -> dict[str, Any]:
    return {
        "row_key": locator.key("issue", str(index)),
        "item_index": index,
        "severity": severity,
        "reason": reason,
        "element_id": element_id or "",
        "raw_json": json.dumps(raw, sort_keys=True, ensure_ascii=False, default=str),
        "source_locator": locator.locator,
        "commit_id": locator.commit_id,
    }


def _edge(
    locator: SourceLocator,
    relationship_id: str,
    type_name: Optional[str],
    kind: str,
    name: Optional[str],
    source_id: str,
    target_id: str,
    *,
    origin: str,
) -> dict[str, Any]:
    return {
        "row_key": locator.key(relationship_id, source_id, target_id),
        "relationship_id": relationship_id,
        "relationship_type": type_name,
        "relationship_kind": kind,
        "relationship_name": name,
        "source_id": source_id,
        "target_id": target_id,
        "origin": origin,
        **locator.provenance(),
    }


def normalize_items(items: list[Any], locator: SourceLocator) -> NormalizedModel:
    """Turn raw SysML v2 JSON items into rows, an issue list, and a report."""

    model = NormalizedModel()
    by_id: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            model.issues.append(
                _issue(
                    locator,
                    index=index,
                    severity="error",
                    reason=f"expected a JSON object, found {type(item).__name__}",
                    element_id=None,
                    raw=item,
                )
            )
            continue
        element = _unwrap(item)
        ident = _element_id(element)
        if ident is None:
            model.issues.append(
                _issue(
                    locator,
                    index=index,
                    severity="error",
                    reason="element has no @id",
                    element_id=None,
                    raw=item,
                )
            )
            continue
        if ident in by_id:
            model.issues.append(
                _issue(
                    locator,
                    index=index,
                    severity="error",
                    reason="repeated element id; the first occurrence was kept",
                    element_id=ident,
                    raw=item,
                )
            )
            continue
        if not _text(element.get("@type")):
            model.issues.append(
                _issue(
                    locator,
                    index=index,
                    severity="warning",
                    reason="element has no @type; kept with an empty element_type",
                    element_id=ident,
                    raw=item,
                )
            )
        by_id[ident] = element

    qualified = _qualified_names(by_id)
    documentation = _documentation(by_id)
    type_counts: Counter[str] = Counter()
    kind_counts: Counter[str] = Counter()
    dangling = 0

    for ident, element in by_id.items():
        type_name = _text(element.get("@type"))
        owner = _owner_of(element)
        description = documentation.get(ident)
        if description is None and type_name in _BODY_TYPES:
            description = _text(element.get("body"))
        ends = _ends(element, owner)
        is_relationship = bool(ends) or "relatedElement" in element
        type_counts[type_name or ""] += 1
        model.elements.append(
            {
                "row_key": locator.key(ident),
                "element_id": ident,
                "element_type": type_name,
                "name": _name_of(element),
                "short_name": _text(element.get("shortName"))
                or _text(element.get("declaredShortName")),
                "qualified_name": qualified.get(ident),
                "owner_id": owner,
                "description": description,
                "is_relationship": is_relationship,
                **locator.provenance(),
                "properties_json": json.dumps(element, sort_keys=True, ensure_ascii=False),
            }
        )
        if ends:
            kind = relationship_kind(type_name)
            for source_id, target_id in ends:
                kind_counts[kind] += 1
                dangling += (source_id not in by_id) + (target_id not in by_id)
                model.relationships.append(
                    _edge(
                        locator,
                        ident,
                        type_name,
                        kind,
                        _name_of(element),
                        source_id,
                        target_id,
                        origin="model",
                    )
                )
        elif owner is not None and not is_relationship:
            kind_counts["ownership"] += 1
            dangling += owner not in by_id
            model.relationships.append(
                _edge(
                    locator,
                    f"owns:{owner}:{ident}",
                    "Ownership",
                    "ownership",
                    None,
                    owner,
                    ident,
                    origin="ownership",
                )
            )

    errors = sum(1 for issue in model.issues if issue["severity"] == "error")
    model.report = {
        "items_received": len(items),
        "elements": len(model.elements),
        "relationships": len(model.relationships),
        "issues_error": errors,
        "issues_warning": len(model.issues) - errors,
        "dangling_references": dangling,
        "element_types": dict(sorted(type_counts.items())),
        "relationship_kinds": dict(sorted(kind_counts.items())),
    }
    return model


__all__ = ["NormalizedModel", "SourceLocator", "normalize_items", "refs", "relationship_kind"]
