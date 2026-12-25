"""Structural identity-evidence derivation for render_version >= 6 pairs.

Split out of ``scoring_backends.py``: self-contained text-comparison
heuristics (alias overlap, acronyms, event editions, hierarchy words,
shared source, opponent/counterparty relations, structured conflicts)
consumed only by ``run_learned_pair_scores``.
"""

from __future__ import annotations

import re
from typing import Any

from backend.modules.ontology.identity_resolution.candidates.reranker_rendering import (
    _strip_control_tokens,
)

_WORD_RE = re.compile(r"[a-z0-9]+")
_YEAR_RE = re.compile(r"\b(?:18|19|20|21)\d{2}\b")
_GENERIC_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "for",
        "in",
        "of",
        "on",
        "the",
        "to",
    }
)
_HIERARCHY_WORDS = frozenset(
    {
        "academy",
        "association",
        "bureau",
        "campus",
        "center",
        "college",
        "commission",
        "committee",
        "department",
        "division",
        "foundation",
        "institute",
        "office",
        "program",
        "school",
        "unit",
        "university",
    }
)


def derive_identity_evidence(left: dict[str, Any], right: dict[str, Any]) -> str:
    sections = derive_identity_evidence_sections(left, right)
    evidence = sections["identity"] + sections["counter"]
    return " | ".join(evidence) if evidence else "none_obvious"


def derive_identity_evidence_sections(
    left: dict[str, Any], right: dict[str, Any]
) -> dict[str, list[str]]:
    identity: list[str] = []
    counter: list[str] = []
    left_names = _name_set(left)
    right_names = _name_set(right)
    overlap = sorted(left_names & right_names)
    if overlap:
        identity.append(f"known_alias_overlap={', '.join(overlap[:3])}")

    acronym = _acronym_relation(left_names, right_names)
    if acronym:
        identity.append(f"acronym_or_initialism_match={acronym}")

    edition = _event_edition_relation(
        str(left.get("canonical_name") or ""),
        str(right.get("canonical_name") or ""),
    )
    if edition:
        if edition.startswith("generic_specific:"):
            identity.append(f"generic_specific_event_relation={edition}")
        else:
            counter.append(f"different_dated_event_editions={edition}")

    hierarchy = _hierarchy_relation(
        str(left.get("canonical_name") or ""),
        str(right.get("canonical_name") or ""),
    )
    if hierarchy:
        counter.append(f"possible_part_or_parent_relation={hierarchy}")

    source = _shared_source_relation(left, right)
    if source:
        counter.append(source)

    opponent = _opponent_relation(left, right)
    if opponent:
        counter.append(f"opponent_or_counterparty_relation={opponent}")

    context_counterparty = _context_counterparty_relation(left, right)
    if context_counterparty:
        counter.append(f"context_counterparty_relation={context_counterparty}")

    conflicts = _structured_conflicts(left, right)
    if conflicts:
        counter.append(f"different_structured_values={', '.join(conflicts[:5])}")

    return {"identity": identity, "counter": counter}


def _name_set(snapshot: dict[str, Any]) -> set[str]:
    names = [str(snapshot.get("canonical_name") or "")]
    names.extend(str(alias) for alias in (snapshot.get("aliases") or []))
    return {norm for name in names if (norm := _normalize(name))}


def _normalize(text: str) -> str:
    return " ".join(_WORD_RE.findall(_strip_control_tokens(text).lower()))


def _tokens(text: str) -> list[str]:
    return _WORD_RE.findall(_strip_control_tokens(text).lower())


def _acronyms(text: str) -> set[str]:
    tokens = [token for token in _tokens(text) if token not in _GENERIC_STOPWORDS]
    if len(tokens) < 2:
        return set()
    acronym = "".join(token[0] for token in tokens)
    return {acronym} if len(acronym) >= 2 else set()


def _acronym_relation(left_names: set[str], right_names: set[str]) -> str:
    for left_name in sorted(left_names):
        for right_name in sorted(right_names):
            if left_name in _acronyms(right_name):
                return f"{left_name}->{right_name}"
            if right_name in _acronyms(left_name):
                return f"{right_name}->{left_name}"
    return ""


def _event_edition_relation(left_name: str, right_name: str) -> str:
    left_norm = _normalize(left_name)
    right_norm = _normalize(right_name)
    if not left_norm or not right_norm or left_norm == right_norm:
        return ""
    left_years = set(_YEAR_RE.findall(left_name))
    right_years = set(_YEAR_RE.findall(right_name))
    left_without_year = _normalize(_YEAR_RE.sub(" ", left_name))
    right_without_year = _normalize(_YEAR_RE.sub(" ", right_name))
    if (
        left_years
        and right_years
        and left_without_year
        and left_without_year == right_without_year
        and left_years != right_years
    ):
        return f"{left_norm}<->{right_norm}"
    if left_without_year and left_without_year == right_norm and left_years:
        return f"generic_specific:{right_norm}<->{left_norm}"
    if right_without_year and right_without_year == left_norm and right_years:
        return f"generic_specific:{left_norm}<->{right_norm}"
    return ""


def _hierarchy_relation(left_name: str, right_name: str) -> str:
    left_tokens = set(_tokens(left_name))
    right_tokens = set(_tokens(right_name))
    if not left_tokens or not right_tokens or left_tokens == right_tokens:
        return ""
    if left_tokens < right_tokens and right_tokens & _HIERARCHY_WORDS:
        return f"{_normalize(left_name)} part_of_or_child_of {_normalize(right_name)}"
    if right_tokens < left_tokens and left_tokens & _HIERARCHY_WORDS:
        return f"{_normalize(right_name)} part_of_or_child_of {_normalize(left_name)}"
    return ""


def _shared_source_relation(left: dict[str, Any], right: dict[str, Any]) -> str:
    left_props = left.get("properties") or {}
    right_props = right.get("properties") or {}
    shared = []
    for key, label in (
        ("__source_url__", "same_source_url"),
        ("__source_title__", "same_source_title"),
    ):
        left_value = _normalize(str(left_props.get(key) or ""))
        right_value = _normalize(str(right_props.get(key) or ""))
        if left_value and left_value == right_value:
            shared.append(label)
    if not shared:
        return ""
    left_name = _normalize(str(left.get("canonical_name") or ""))
    right_name = _normalize(str(right.get("canonical_name") or ""))
    summaries = " ".join(
        [
            _normalize(str(left.get("context_summary") or "")),
            _normalize(str(right.get("context_summary") or "")),
        ]
    )
    both_names = bool(
        left_name and right_name and left_name in summaries and right_name in summaries
    )
    relation = "context_mentions_both_names" if both_names else "same_source_only"
    return f"shared_source_relation={relation}; fields={'+'.join(shared)}"


def _opponent_relation(left: dict[str, Any], right: dict[str, Any]) -> str:
    left_name = _normalize(str(left.get("canonical_name") or ""))
    right_name = _normalize(str(right.get("canonical_name") or ""))
    checks = (
        ("left", left.get("properties") or {}, right_name),
        ("right", right.get("properties") or {}, left_name),
    )
    for side, props, other_name in checks:
        if not other_name:
            continue
        for key, value in sorted(props.items()):
            key_norm = _normalize(str(key))
            if not any(
                word in key_norm.split() for word in ("opponent", "counterparty", "versus", "vs")
            ):
                continue
            value_norm = _normalize(str(value))
            if value_norm and (value_norm == other_name or other_name in value_norm):
                return f"{side}.{key_norm} references other entity"
    return ""


def _context_counterparty_relation(left: dict[str, Any], right: dict[str, Any]) -> str:
    left_name = _normalize(str(left.get("canonical_name") or ""))
    right_name = _normalize(str(right.get("canonical_name") or ""))
    if not left_name or not right_name or left_name == right_name:
        return ""
    texts = [
        _normalize(str(left.get("context_summary") or "")),
        _normalize(str(right.get("context_summary") or "")),
        _normalize(str((left.get("properties") or {}).get("__source_title__") or "")),
        _normalize(str((right.get("properties") or {}).get("__source_title__") or "")),
    ]
    combined = " ".join(text for text in texts if text)
    if left_name not in combined or right_name not in combined:
        return ""
    return "both_different_names_appear_in_shared_context"


def _shadow_names(props: dict[str, Any]) -> frozenset[str]:
    tabular = props.get("_tabular")
    if not isinstance(tabular, dict):
        return frozenset()
    names = tabular.get("time_series_properties")
    if not isinstance(names, list):
        return frozenset()
    return frozenset(str(name) for name in names)


def _structured_conflicts(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    left_props = left.get("properties") or {}
    right_props = right.get("properties") or {}
    # Latest-value time-series shadows disagree between two athletes almost by
    # definition (different seasons observed); letting them in would crowd the
    # five-slot counter-evidence budget out of its genuinely discriminative
    # static conflicts.
    shadows = _shadow_names(left_props) | _shadow_names(right_props)
    conflicts = []
    for key in sorted(set(left_props) & set(right_props)):
        if str(key).startswith("__") or key in shadows:
            continue
        left_value = left_props.get(key)
        right_value = right_props.get(key)
        if not isinstance(left_value, (str, int, float)) or not isinstance(
            right_value, (str, int, float)
        ):
            continue
        left_norm = _normalize(str(left_value))
        right_norm = _normalize(str(right_value))
        if left_norm and right_norm and left_norm != right_norm:
            conflicts.append(str(key))
    return conflicts
