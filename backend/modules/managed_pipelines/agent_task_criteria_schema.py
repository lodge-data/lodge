"""Validated schema for delivered-document acceptance criteria."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

#: Criterion kinds the gate can evaluate. Generation rejects anything else
#: with a repairable blocker so unevaluable contracts never reach the runtime.
SUPPORTED_ACCEPTANCE_KINDS = (
    "required_section",
    "min_table_rows_for_section",
    "requires_citation_markers",
    "min_word_count_for_section",
    "table_ties_to_entities",
    "heading_names_trigger_field",
)

#: Default citation-marker pattern: ``Source:`` labels and bracketed
#: references like ``[1]`` or ``[FDA Guidance, 2026]``. Matched
#: case-insensitively over section narrative and table cell text.
DEFAULT_CITATION_MARKER_PATTERN = r"\bsource\s*:|\[[^\[\]\n]+\]"

#: Allowed keys per kind: the shared section selector plus the kind's own
#: threshold. Unknown keys are rejected so a typo'd threshold name cannot
#: silently disable a check.
_ALLOWED_KEYS_BY_KIND = {
    "required_section": frozenset({"kind", "section", "section_regex"}),
    "min_table_rows_for_section": frozenset({"kind", "section", "section_regex", "min_rows"}),
    "requires_citation_markers": frozenset(
        {"kind", "section", "section_regex", "min_count", "pattern"}
    ),
    "min_word_count_for_section": frozenset({"kind", "section", "section_regex", "min_words"}),
    "table_ties_to_entities": frozenset(
        {
            "kind",
            "section",
            "section_regex",
            "entity_type",
            "filter_property",
            "filter_value_from_trigger",
            "sum_column",
            "sum_property",
        }
    ),
    "heading_names_trigger_field": frozenset({"kind", "trigger_field"}),
}

_THRESHOLD_FIELD_BY_KIND = {
    "min_table_rows_for_section": "min_rows",
    "requires_citation_markers": "min_count",
    "min_word_count_for_section": "min_words",
}


@dataclass(frozen=True)
class AcceptanceCriterion:
    """One parsed, validated acceptance check."""

    kind: str
    section: str | None
    section_regex: str | None
    threshold: int | None = None
    pattern: str | None = None
    entity_type: str | None = None
    filter_property: str | None = None
    filter_value_from_trigger: str | None = None
    sum_column: str | None = None
    sum_property: str | None = None
    trigger_field: str | None = None

    @property
    def section_label(self) -> str:
        if self.section is not None:
            return repr(self.section)
        return f"regex {self.section_regex!r}"

    def matches_heading(self, heading_text: str) -> bool:
        if self.section is not None:
            return _normalize(self.section) in _normalize(heading_text)
        assert self.section_regex is not None
        return re.search(self.section_regex, heading_text, re.IGNORECASE) is not None


def parse_acceptance_criteria(value: Any) -> list[AcceptanceCriterion]:
    """Parse and validate ``acceptance_criteria``; raise ``ValueError`` on bad shape.

    Every message starts with ``acceptance_criteria[...]`` (or names the
    field) so callers can prefix their own context — generation wraps these
    into ``agent_nodes[i].output_contract.<message>`` repairable blockers.
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("acceptance_criteria must be a list of criterion objects")
    criteria: list[AcceptanceCriterion] = []
    for index, raw in enumerate(value):
        if not isinstance(raw, dict):
            raise ValueError(f"acceptance_criteria[{index}] must be an object")
        kind = raw.get("kind")
        if kind not in SUPPORTED_ACCEPTANCE_KINDS:
            supported = ", ".join(SUPPORTED_ACCEPTANCE_KINDS)
            raise ValueError(
                f"acceptance_criteria[{index}].kind {kind!r} is not supported; "
                f"supported kinds: {supported}"
            )
        unknown = set(raw) - _ALLOWED_KEYS_BY_KIND[kind]
        if unknown:
            allowed = ", ".join(sorted(_ALLOWED_KEYS_BY_KIND[kind]))
            raise ValueError(
                f"acceptance_criteria[{index}] has unsupported keys for kind "
                f"{kind}: {', '.join(sorted(unknown))}; allowed keys: {allowed}"
            )
        if kind == "heading_names_trigger_field":
            section, section_regex = None, None
        else:
            section, section_regex = _parse_section_selector(raw, index)
        threshold = None
        threshold_field = _THRESHOLD_FIELD_BY_KIND.get(kind)
        if threshold_field is not None:
            threshold = _positive_int(raw.get(threshold_field), index, threshold_field)
        pattern = None
        if kind == "requires_citation_markers" and raw.get("pattern") is not None:
            pattern = _valid_regex(raw["pattern"], index, "pattern")
        ledger_fields: dict[str, str] = {}
        trigger_field = None
        if kind == "heading_names_trigger_field":
            trigger_field = _required_str(raw.get("trigger_field"), index, "trigger_field")
        if kind == "table_ties_to_entities":
            for field_name in ("entity_type", "filter_property", "filter_value_from_trigger"):
                ledger_fields[field_name] = _required_str(raw.get(field_name), index, field_name)
            sum_column = raw.get("sum_column")
            sum_property = raw.get("sum_property")
            if (sum_column is None) != (sum_property is None):
                raise ValueError(
                    f"acceptance_criteria[{index}] must set sum_column and "
                    "sum_property together or not at all"
                )
            if sum_column is not None:
                ledger_fields["sum_column"] = _required_str(sum_column, index, "sum_column")
                ledger_fields["sum_property"] = _required_str(sum_property, index, "sum_property")
        criteria.append(
            AcceptanceCriterion(
                kind=kind,
                section=section,
                section_regex=section_regex,
                threshold=threshold,
                pattern=pattern,
                trigger_field=trigger_field,
                **ledger_fields,
            )
        )
    return criteria


def normalized_acceptance_criteria(value: Any) -> list[dict[str, Any]]:
    """Canonical storable form of ``acceptance_criteria`` (validated, coerced)."""
    normalized: list[dict[str, Any]] = []
    for criterion in parse_acceptance_criteria(value):
        item: dict[str, Any] = {"kind": criterion.kind}
        if criterion.section is not None:
            item["section"] = criterion.section
        if criterion.section_regex is not None:
            item["section_regex"] = criterion.section_regex
        threshold_field = _THRESHOLD_FIELD_BY_KIND.get(criterion.kind)
        if threshold_field is not None:
            item[threshold_field] = criterion.threshold
        if criterion.pattern is not None:
            item["pattern"] = criterion.pattern
        for field_name in (
            "entity_type",
            "filter_property",
            "filter_value_from_trigger",
            "sum_column",
            "sum_property",
            "trigger_field",
        ):
            field_value = getattr(criterion, field_name)
            if field_value is not None:
                item[field_name] = field_value
        normalized.append(item)
    return normalized


def _required_str(value: Any, index: int, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"acceptance_criteria[{index}].{field} must be a non-empty string")
    return value.strip()


def _parse_section_selector(
    raw: dict[str, Any],
    index: int,
) -> tuple[str | None, str | None]:
    section = raw.get("section")
    section_regex = raw.get("section_regex")
    if (section is None) == (section_regex is None):
        raise ValueError(
            f"acceptance_criteria[{index}] must set exactly one of "
            "section (literal heading text) or section_regex"
        )
    if section is not None:
        if not isinstance(section, str) or not section.strip():
            raise ValueError(f"acceptance_criteria[{index}].section must be non-empty heading text")
        return section.strip(), None
    return None, _valid_regex(section_regex, index, "section_regex")


def _valid_regex(value: Any, index: int, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"acceptance_criteria[{index}].{field} must be a non-empty regex string")
    try:
        re.compile(value)
    except re.error as exc:
        raise ValueError(
            f"acceptance_criteria[{index}].{field} is not a valid regex: {exc}"
        ) from exc
    return value


def _positive_int(value: Any, index: int, field: str) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"acceptance_criteria[{index}].{field} must be a positive integer")
    try:
        coerced = int(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"acceptance_criteria[{index}].{field} must be a positive integer"
        ) from exc
    if coerced < 1:
        raise ValueError(f"acceptance_criteria[{index}].{field} must be a positive integer")
    return coerced


def _normalize(text: str) -> str:
    return " ".join(text.split()).casefold()
