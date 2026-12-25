"""Per-task, machine-checked acceptance criteria for agent-task deliverables.

Why this exists: the goal gate trusts the agent's self-report and the
coverage gate is a volume tripwire — neither can catch a run that delivers a
*large* report while skipping an entire required section. A scheduled report
run self-certified "Goal complete" with no access/policy section, no
period-over-period deltas, and no narrative analysis; its raw-row appendices
alone satisfied the coverage floor. Acceptance criteria existed only as
goal_prompt prose the agent graded itself on. This gate makes them data: the
task's ``output_contract.acceptance_criteria`` lists structured checks that
are evaluated against the delivered DOCX bytes after every run, and the node
fails listing every unmet criterion precisely.

Criterion schema
----------------
``acceptance_criteria`` is a list of objects. Every criterion identifies its
target section by exactly one of:

- ``section``: literal heading text, matched case-insensitively as a
  substring of a heading paragraph's text (whitespace-normalized);
- ``section_regex``: a Python regex searched case-insensitively against each
  heading paragraph's text.

Headings are paragraphs styled ``Title`` (level 0) or ``Heading N`` — the
styles python-docx ``add_heading`` produces, which is how the sandbox builds
deliverables. A section spans from its matched heading to the next heading of
the same or higher level, so subsection content counts toward its parent.
When a criterion matches multiple headings (across one or several delivered
DOCX volumes), measurements aggregate across all matched sections.

Supported kinds
---------------
- ``required_section``: the section heading must exist in the delivered DOCX.
- ``min_table_rows_for_section`` (``min_rows``): tables inside the section
  (subsections included) must total at least ``min_rows`` rows. Header rows
  count; cell emptiness is a content-quality question this floor does not
  judge.
- ``requires_citation_markers`` (``min_count``, optional ``pattern``): the
  section's narrative paragraphs and table cell text must contain at least
  ``min_count`` matches of the citation pattern. The default pattern matches
  ``Source:`` markers and bracketed references like ``[1]`` or
  ``[FDA Guidance, 2026]``; override with ``pattern`` (case-insensitive
  regex) when the deliverable uses a different citation convention.
- ``min_word_count_for_section`` (``min_words``): the section's narrative
  paragraphs must total at least ``min_words`` words. Table cell text and
  subsection headings are excluded — this is the narrative floor that catches
  table-only sections passing as "analysis".
- ``table_ties_to_entities`` (``entity_type``, ``filter_property``,
  ``filter_value_from_trigger``, optional ``sum_column`` + ``sum_property``):
  the section's tables must tie to the live ontology. The expected row set is
  every live entity of ``entity_type`` whose ``filter_property`` equals the
  run's trigger-payload field ``filter_value_from_trigger``; the section's
  data rows (every table row minus one header row per table) must equal that
  count exactly. With ``sum_column``/``sum_property`` set, the numeric total
  of the named table column must equal the summed entity property within
  0.01. This is the independent recomputation gate: a delivered report whose
  numbers do not tie to the ledger fails, listing count and totals.
- ``heading_names_trigger_field`` (``trigger_field``): the trigger payload
  field's value (e.g. the request id) must appear somewhere in the document's
  headings or section text, so a deliverable drafted for the WRONG object
  cannot pass on structure alone. No section selector: the whole document
  qualifies.

Boundaries (documented, by design)
----------------------------------
- Criteria are evaluated against File-kind DOCX deliverables only, via the
  same loading machinery as the coverage gate (test runs carry archived
  inline bytes; live runs read object storage). A task that defines criteria
  but delivers no DOCX fails: the criteria are a contract that a measurable
  DOCX exists.
- Malformed stored criteria fail the node (fail closed) rather than being
  skipped: a task whose contract cannot be evaluated must not pass on the
  strength of unevaluated checks. Generation validates the shape at
  authoring time, so this only fires for contracts edited outside that path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from docx.document import Document as DocumentObject
from docx.text.paragraph import Paragraph
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.agent_task_artifact_coverage import (
    delivered_docx_artifacts,
    open_delivered_docx,
)
from backend.modules.managed_pipelines.agent_task_criteria_schema import (
    DEFAULT_CITATION_MARKER_PATTERN,
    AcceptanceCriterion,
)
from backend.modules.managed_pipelines.agent_task_criteria_schema import (
    SUPPORTED_ACCEPTANCE_KINDS as SUPPORTED_ACCEPTANCE_KINDS,
)
from backend.modules.managed_pipelines.agent_task_criteria_schema import (
    normalized_acceptance_criteria as normalized_acceptance_criteria,
)
from backend.modules.managed_pipelines.agent_task_criteria_schema import (
    parse_acceptance_criteria as parse_acceptance_criteria,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def validate_acceptance_criteria(
    session: Session,
    *,
    project: Project,
    output_contract: dict[str, Any],
    generated_assets: list[dict[str, Any]],
    artifacts: list[tuple[str, bytes]] | None = None,
    trigger_payload: dict[str, Any] | None = None,
) -> None:
    """Fail the node when any acceptance criterion is unmet by the delivered DOCX.

    Runs last in the gate sequence: the goal gate (self-report) and coverage
    gate (volume tripwire) have passed, so this is the per-task definition of
    done — sections, table floors, citation markers, narrative floors —
    measured independently from the delivered bytes.

    ``artifacts`` lets the gate pipeline fetch the delivered blobs once and
    share them across gates; ``None`` fetches here.
    """
    raw_criteria = output_contract.get("acceptance_criteria")
    if not raw_criteria:
        return
    try:
        criteria = parse_acceptance_criteria(raw_criteria)
    except ValueError as exc:
        raise ManagedPipelineValidationError(
            "agent task output_contract.acceptance_criteria is malformed and "
            f"cannot be evaluated: {exc}; fix the task's output contract "
            "before rerunning"
        ) from exc
    if artifacts is None:
        artifacts = delivered_docx_artifacts(
            session, project=project, generated_assets=generated_assets
        )
    if not artifacts:
        raise ManagedPipelineValidationError(
            "agent task output_contract defines "
            f"{len(criteria)} acceptance criteria, but the run delivered no "
            "DOCX file to evaluate them against; a rerun must deliver the "
            "report as a .docx file artifact"
        )
    sections: list[_Section] = []
    for filename, content in artifacts:
        sections.extend(_document_sections(open_delivered_docx(filename, content)))
    failures = []
    for criterion in criteria:
        if criterion.kind == "heading_names_trigger_field":
            failure = _evaluate_heading_trigger_criterion(
                criterion, sections, trigger_payload=trigger_payload or {}
            )
        elif criterion.kind == "table_ties_to_entities":
            failure = _evaluate_ledger_criterion(
                criterion,
                sections,
                session=session,
                project=project,
                trigger_payload=trigger_payload or {},
            )
        else:
            failure = _evaluate_criterion(criterion, sections)
        if failure is not None:
            failures.append(failure)
    if not failures:
        return
    artifact_names = ", ".join(filename for filename, _content in artifacts)
    raise ManagedPipelineValidationError(
        "delivered artifact does not satisfy the task's acceptance criteria "
        f"({len(failures)} of {len(criteria)} unmet; measured {artifact_names}): "
        + "; ".join(failures)
        + ". A rerun must produce every listed section and measure before "
        "marking the goal complete — each item above names the section and "
        "the exact shortfall."
    )


@dataclass
class _Section:
    """One heading and the content attributed to it (subsections included)."""

    heading: str
    narrative_words: int
    table_rows: int
    citation_text: list[str]
    #: Full cell grids (one per table, rows of cell text) so ledger-tie
    #: criteria can count data rows and total a named column.
    tables: list[list[list[str]]]


def _document_sections(document: DocumentObject) -> list[_Section]:
    """Split a DOCX body into heading-rooted sections in document order.

    Iterates paragraphs and tables interleaved (``iter_inner_content``),
    opening a section at each ``Title``/``Heading N`` paragraph. Content is
    attributed to every open section whose heading level is at or above it on
    the stack, so a level-2 subsection's tables also count toward its level-1
    parent. Content before the first heading belongs to no section.
    """
    sections: list[_Section] = []
    stack: list[tuple[int, _Section]] = []
    for block in document.iter_inner_content():
        if hasattr(block, "rows"):
            row_count = len(block.rows)
            grid = [[cell.text for cell in row.cells] for row in block.rows]
            cell_text = [text for row in grid for text in row if text.strip()]
            for _level, section in stack:
                section.table_rows += row_count
                section.citation_text.extend(cell_text)
                section.tables.append(grid)
            continue
        text = block.text.strip()
        level = _heading_level(block)
        if level is not None:
            while stack and stack[-1][0] >= level:
                stack.pop()
            section = _Section(
                heading=text, narrative_words=0, table_rows=0, citation_text=[], tables=[]
            )
            sections.append(section)
            stack.append((level, section))
            continue
        if not text:
            continue
        words = len(text.split())
        for _level, section in stack:
            section.narrative_words += words
            section.citation_text.append(text)
    return sections


def _heading_level(paragraph: Paragraph) -> int | None:
    style = getattr(paragraph, "style", None)
    style_name = str(getattr(style, "name", "") or "")
    if style_name == "Title":
        return 0
    match = re.fullmatch(r"heading\s+(\d+)", style_name, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None


def _matched_sections(
    criterion: AcceptanceCriterion,
    sections: list[_Section],
) -> tuple[list[_Section], str]:
    """Sections matching the criterion's selector, plus its failure label."""
    matched = [section for section in sections if criterion.matches_heading(section.heading)]
    return matched, f"{criterion.kind} {criterion.section_label}"


_SECTION_MISSING = (
    "section missing — no Title/Heading-styled paragraph matches in the delivered DOCX"
)


def _evaluate_criterion(
    criterion: AcceptanceCriterion,
    sections: list[_Section],
) -> str | None:
    """Return a precise failure description, or ``None`` when the criterion holds."""
    matched, label = _matched_sections(criterion, sections)
    if not matched:
        return f"{label}: {_SECTION_MISSING}"
    if criterion.kind == "required_section":
        return None
    if criterion.kind == "min_table_rows_for_section":
        rows = sum(section.table_rows for section in matched)
        assert criterion.threshold is not None
        if rows >= criterion.threshold:
            return None
        return f"{label}: table rows {rows} < {criterion.threshold}"
    if criterion.kind == "requires_citation_markers":
        pattern = criterion.pattern or DEFAULT_CITATION_MARKER_PATTERN
        count = sum(
            len(re.findall(pattern, text, re.IGNORECASE))
            for section in matched
            for text in section.citation_text
        )
        assert criterion.threshold is not None
        if count >= criterion.threshold:
            return None
        return f"{label}: citation markers {count} < {criterion.threshold} (pattern: {pattern})"
    assert criterion.kind == "min_word_count_for_section"
    words = sum(section.narrative_words for section in matched)
    assert criterion.threshold is not None
    if words >= criterion.threshold:
        return None
    return f"{label}: narrative words {words} < {criterion.threshold} (table text excluded)"


def _evaluate_ledger_criterion(
    criterion: AcceptanceCriterion,
    sections: list[_Section],
    *,
    session: Session,
    project: Project,
    trigger_payload: dict[str, Any],
) -> str | None:
    """Recompute the expected rows from live entities and tie the section's
    tables to them: exact data-row count, and (optionally) an exact column
    total within 0.01. Returns a precise failure description or ``None``.
    """
    from sqlmodel import select

    from backend.models.knowledge.entities import Entity

    assert criterion.entity_type is not None
    assert criterion.filter_property is not None
    assert criterion.filter_value_from_trigger is not None
    label = f"{criterion.kind} {criterion.section_label}"
    if criterion.filter_value_from_trigger not in trigger_payload:
        return (
            f"{label}: trigger payload has no field "
            f"{criterion.filter_value_from_trigger!r} to tie against"
        )
    expected_value = _normalize_scalar(trigger_payload[criterion.filter_value_from_trigger])
    # Rejoin readable values before cross-type equality and numeric totals.
    rows = session.exec(
        select(Entity)
        .where(Entity.project_id == project.id)
        .where(Entity.entity_type == criterion.entity_type)
        .where(main_owned_clause(Entity))
    ).all()
    from backend.modules.managed_pipelines.ledger_inputs import readable_ledger_rows

    names = {criterion.filter_property}
    if criterion.sum_property:
        names.add(criterion.sum_property)
    readable = readable_ledger_rows(session, project.id, rows, names)
    matched_entities = [
        (row["canonical_name"], row["properties"])
        for row in readable
        if _normalize_scalar(row["properties"].get(criterion.filter_property)) == expected_value
    ]
    expected_count = len(matched_entities)
    matched_sections, _label = _matched_sections(criterion, sections)
    if not matched_sections:
        return f"{label}: {_SECTION_MISSING}"
    tables = [table for section in matched_sections for table in section.tables]
    data_rows = sum(max(0, len(table) - 1) for table in tables)
    if data_rows != expected_count:
        return (
            f"{label}: document has {data_rows} data rows but the ledger has "
            f"{expected_count} {criterion.entity_type} rows with "
            f"{criterion.filter_property}={expected_value!r}"
        )
    if criterion.sum_column is None or criterion.sum_property is None:
        return None
    expected_total = 0.0
    for canonical_name, properties in matched_entities:
        parsed = _parse_number(str(properties.get(criterion.sum_property, "")))
        if parsed is None:
            return (
                f"{label}: ledger {criterion.entity_type} "
                f"{canonical_name!r} has no numeric "
                f"{criterion.sum_property} to total"
            )
        expected_total += parsed
    document_total = 0.0
    column_found = False
    for table in tables:
        if not table:
            continue
        header = [_normalize(cell) for cell in table[0]]
        column_index = next(
            (
                index
                for index, cell in enumerate(header)
                if _normalize(criterion.sum_column) in cell
            ),
            None,
        )
        if column_index is None:
            continue
        column_found = True
        for row in table[1:]:
            if column_index >= len(row):
                continue
            parsed = _parse_number(row[column_index])
            if parsed is not None:
                document_total += parsed
    if not column_found:
        return (
            f"{label}: no table in the section has a column matching "
            f"{criterion.sum_column!r} to total"
        )
    if abs(document_total - expected_total) > 0.01:
        return (
            f"{label}: column {criterion.sum_column!r} totals "
            f"{document_total:,.2f} but the ledger "
            f"{criterion.sum_property} total is {expected_total:,.2f}"
        )
    return None


def _evaluate_heading_trigger_criterion(
    criterion: AcceptanceCriterion,
    sections: list[_Section],
    *,
    trigger_payload: dict[str, Any],
) -> str | None:
    """At least one heading must name the trigger field's value verbatim, so a
    deliverable drafted for the WRONG object (e.g. another request on the same
    account) cannot pass on structure alone."""
    assert criterion.trigger_field is not None
    label = f"{criterion.kind} {criterion.trigger_field!r}"
    if criterion.trigger_field not in trigger_payload:
        return f"{label}: trigger payload has no field {criterion.trigger_field!r}"
    expected = _normalize(str(trigger_payload[criterion.trigger_field]))
    if not expected:
        return f"{label}: trigger field {criterion.trigger_field!r} is empty"
    for section in sections:
        if expected in _normalize(section.heading):
            return None
        if any(expected in _normalize(text) for text in section.citation_text):
            return None
    return (
        f"{label}: nothing in the document names "
        f"{str(trigger_payload[criterion.trigger_field])!r} "
        "- the deliverable does not identify the object this run is for"
    )


def _normalize_scalar(value: Any) -> str:
    """Compare trigger strings against JSONB numbers: '5100' == 5100 == 5100.0."""
    text = str(value if value is not None else "").strip()
    parsed = _parse_number(text)
    if parsed is not None and parsed == int(parsed):
        return str(int(parsed))
    return text.casefold()


def _parse_number(text: str) -> float | None:
    """Parse a numeric cell: currency symbols, thousands separators, and
    accounting-style parenthesized negatives. Returns ``None`` for prose."""
    cleaned = re.sub(r"[\s,$]", "", text)
    if not cleaned:
        return None
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = cleaned[1:-1].strip()
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return -value if negative else value


def _normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


__all__ = [
    "DEFAULT_CITATION_MARKER_PATTERN",
    "SUPPORTED_ACCEPTANCE_KINDS",
    "AcceptanceCriterion",
    "normalized_acceptance_criteria",
    "parse_acceptance_criteria",
    "validate_acceptance_criteria",
]
