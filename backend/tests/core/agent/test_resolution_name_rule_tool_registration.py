"""Registration-time contracts for the resolution name-rule tools.

These exist because the absence of them cost a full agent run. The apply
tool declared ``is_read_only() -> False`` and overrode neither
``mutation_kind`` nor ``preview``; ``ToolRegistry`` refuses such a tool,
so ``build_tool_registry`` raised and every research turn on a project
with entities died before the model was called. The permission rail did
its job loudly -- but nothing in the suite ever built a registry, so the
first thing to run the check was production.

The registry validates on ``register_*``, and these constructors only
store their arguments, so the real contract is reachable without a
database.
"""

from typing import Any

import pytest

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import UNCLASSIFIED
from backend.core.agent.registry import ToolRegistry
from backend.core.agent.resolution_name_rule_tools import (
    ApplyResolutionNameRulesTool,
    ResolutionNameRuleReportTool,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_NAME_RULE_ADJUDICATE,
    RESOLUTION_NAME_RULE_SAME_ENTITY,
)

PROJECT_ID = "a0000144-0000-4000-9000-000000000144"


def _session_factory() -> Any:  # pragma: no cover - never entered
    raise AssertionError("registration must not open a session")


def _apply_tool() -> ApplyResolutionNameRulesTool:
    import uuid

    return ApplyResolutionNameRulesTool(_session_factory, uuid.UUID(PROJECT_ID))


def _report_tool() -> ResolutionNameRuleReportTool:
    import uuid

    return ResolutionNameRuleReportTool(_session_factory, uuid.UUID(PROJECT_ID))


def test_both_tools_survive_registration() -> None:
    """The regression itself: this raised ValueError and killed the run."""

    registry = ToolRegistry()
    registry.register_query(_report_tool())
    registry.register_query(_apply_tool())


def test_apply_tool_is_classified_as_a_mutation() -> None:
    tool = _apply_tool()
    assert tool.is_read_only() is False
    assert tool.mutation_kind({}) != UNCLASSIFIED
    assert type(tool).mutation_kind is not Tool.mutation_kind


def test_report_tool_stays_read_only() -> None:
    """The report ranks groups and writes nothing; gating it would be noise."""

    assert _report_tool().is_read_only() is True


def test_preview_names_the_merging_rules_individually() -> None:
    """An operator approves merges by name, not by count."""

    preview = _apply_tool().preview(
        {
            "entity_type_name": "organization",
            "rules": [
                {
                    "name": "CIA",
                    "decision": RESOLUTION_NAME_RULE_SAME_ENTITY,
                    "aliases": ["Central Intelligence Agency"],
                },
                {"name": "Headquarters", "decision": RESOLUTION_NAME_RULE_ADJUDICATE},
            ],
        }
    )
    assert preview is not None
    rendered = " ".join(value for _label, value in preview.details)
    assert "CIA" in rendered
    # The alias is the part that widens the merge beyond one name, so it
    # must be visible rather than folded into a count.
    assert "Central Intelligence Agency" in rendered
    assert "organization" in preview.subject
    assert "1 name(s)" in preview.summary or "Rule 1" in preview.summary


def test_preview_reports_refusals_without_naming_them() -> None:
    """``adjudicate`` changes nothing an operator must audit name by name."""

    preview = _apply_tool().preview(
        {
            "entity_type_name": "organization",
            "rules": [
                {"name": "Headquarters", "decision": RESOLUTION_NAME_RULE_ADJUDICATE},
                {"name": "Director", "decision": RESOLUTION_NAME_RULE_ADJUDICATE},
            ],
        }
    )
    assert preview is not None
    assert ("send to adjudicator", "2 name(s)") in preview.details
    # Nothing merges, so nothing is irreversible.
    assert preview.reversible is True


def test_preview_marks_merging_batches_irreversible() -> None:
    """A ``same_entity`` rule collapses entities on the next run."""

    preview = _apply_tool().preview(
        {
            "entity_type_name": "organization",
            "rules": [{"name": "CIA", "decision": RESOLUTION_NAME_RULE_SAME_ENTITY}],
        }
    )
    assert preview is not None
    assert preview.reversible is False


def test_preview_survives_malformed_input() -> None:
    """Preview runs before validation, so it sees whatever the model sent."""

    tool = _apply_tool()
    for payload in (
        {},
        {"rules": "not-a-list"},
        {"entity_type_name": "organization", "rules": [None, 7, {"decision": "x"}]},
    ):
        preview = tool.preview(payload)
        assert preview is not None
        assert preview.summary.strip()
        assert preview.subject.strip()


@pytest.mark.parametrize("tool_factory", [_report_tool, _apply_tool])
def test_schema_name_matches_registered_name(tool_factory: Any) -> None:
    tool = tool_factory()
    assert tool.schema()["name"] == tool.name()
