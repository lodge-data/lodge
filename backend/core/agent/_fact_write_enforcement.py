"""Harness-level fact-write enforcement (lineage redesign).

Some tool actions produce
attestable facts — code applications backed by document chunks,
markdown cells citing rows, analysis paragraphs sourced from
tables — and the relevant action handlers are wired to
emit ``record_citations`` edges when the agent populates
``asset_refs``. That's a *capability*. This module adds the
matching *observability gate*: when a fact-producing action runs
without ``asset_refs``, the loop logs a structured warning so
operators can spot prompt regressions where the model stopped
attaching sources.

Design notes
------------

- **Warning, never raising.** Citation emission is observability;
  blocking a write because a ref is missing would be worse than the
  silent fact-without-source case it's trying to flag. The warning
  goes through ``logger.warning`` with ``extra`` fields so structured
  log shippers can aggregate by ``(tool, action)``.

- **Central registry, not per-tool decorators.** Three actions are
  fact-producing today; the registry below is the single source of
  truth. Adding a new fact-producing action is a one-line append. A
  decorator would scatter the policy across three tool modules and
  fragment the test surface.

- **Single hook point in :mod:`backend.core.agent.loop`.** The loop
  calls :func:`warn_if_missing_asset_refs` right before each
  ``tool.execute(tool_input)``. Tools themselves stay unmodified —
  the enforcement is harness-level so when a new tool is wired in,
  the registry update is enough.

The action name comes out of ``tool_input["action"]`` for tools
that use the action-dispatch pattern. Tools that don't dispatch
on ``action`` register with ``action=None`` and the check fires on
every call.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger(__name__)


# Cap on how much of ``action`` we echo into structured logs. Every
# registry entry today has a static ``action``, so the value logged
# would also be static. But the ``(tool, None)`` fallback lookup means
# a future tool-wide entry would make ``action`` attacker-controlled
# (LLM-controlled, really) and unbounded — a megabyte string would
# land verbatim in log shippers. Truncate defensively so adding an
# unkeyed entry later can't open a log-DOS vector.
_MAX_ACTION_LOG_LEN = 128


@dataclass(frozen=True)
class FactProducingAction:
    """One ``(tool, action)`` pair whose writes are attestations.

    ``hint`` is a short sentence describing what kinds of source
    assets the agent should attach. Included in the warning so an
    operator chasing a regression doesn't have to grep code to
    learn what was expected.
    """

    tool_name: str
    action: Optional[str]
    hint: str


# Source of truth for "which tool actions emit attestable facts".
# When a new fact-producing tool ships, add the entry here and cover it
# in ``backend/tests/unit/misc/test_fact_write_enforcement.py``.
FACT_PRODUCING_ACTIONS: tuple[FactProducingAction, ...] = (
    FactProducingAction(
        tool_name="control_document_workspace",
        action="append_text",
        hint=(
            "Pass ``asset_refs`` when appended prose states facts "
            "summarized from source documents, tables, or other assets."
        ),
    ),
    FactProducingAction(
        tool_name="control_document_workspace",
        action="replace_text",
        hint=(
            "Pass ``asset_refs`` when replacement prose states facts "
            "summarized from source documents, tables, or other assets."
        ),
    ),
    FactProducingAction(
        tool_name="control_document_workspace",
        action="replace_text_at",
        hint=(
            "Pass ``asset_refs`` when the edited span changes the "
            "source evidence supporting a factual claim."
        ),
    ),
    FactProducingAction(
        tool_name="control_spreadsheet_workspace",
        action="write_cells",
        hint=("Pass ``asset_refs`` for source assets backing generated cell values."),
    ),
    FactProducingAction(
        tool_name="control_spreadsheet_workspace",
        action="write_range",
        hint=("Pass ``asset_refs`` for source assets backing generated ranges."),
    ),
    FactProducingAction(
        tool_name="control_spreadsheet_workspace",
        action="set_formulas",
        hint=(
            "Pass ``asset_refs`` for any source data or methodology the formulas are derived from."
        ),
    ),
)


# Indexed for O(1) lookup by (tool_name, action). Built once at
# import — the registry is intentionally static.
_INDEX: dict[tuple[str, Optional[str]], FactProducingAction] = {
    (entry.tool_name, entry.action): entry for entry in FACT_PRODUCING_ACTIONS
}


def _has_asset_refs(tool_input: dict[str, Any]) -> bool:
    """True iff the call carries a non-empty ``asset_refs`` list.

    Mirrors :func:`backend.core.agent._citation_refs.parse_asset_refs`'s
    validation posture: a non-list value or empty list counts as
    "missing" so the warning fires when the agent's payload would
    have produced zero citation edges anyway. The downstream parser
    re-validates each entry's shape; this gate only asks whether the
    *attempt* was made.
    """
    raw = tool_input.get("asset_refs")
    if not isinstance(raw, list):
        return False
    return len(raw) > 0


def warn_if_missing_asset_refs(
    tool_name: str,
    tool_input: dict[str, Any],
    *,
    iteration: Optional[int] = None,
) -> None:
    """Log a structured warning when a fact-producing tool action
    runs without ``asset_refs``.

    Called by :mod:`backend.core.agent.loop` immediately before
    ``tool.execute(tool_input)``. No-ops when the
    ``(tool_name, action)`` pair isn't in
    :data:`FACT_PRODUCING_ACTIONS`. Never raises.

    ``iteration`` is the loop's turn counter when known; included in
    the structured fields so a log aggregator can correlate the
    warning back to a specific position in the conversation.
    """
    # Most calls are non-fact-producing — short-circuit before any
    # other work.
    if not tool_input:
        return
    if not isinstance(tool_input, dict):
        return
    raw_action = tool_input.get("action")
    # ``action`` flows from LLM-controlled JSON; a list/dict value
    # would be unhashable and crash ``_INDEX.get`` below, which would
    # propagate out of an observability hook and break the tool-exec
    # loop. Only string actions can be registry keys, so anything else
    # is treated as "unknown action" and falls through to the unkeyed
    # lookup.
    action: Optional[str] = raw_action if isinstance(raw_action, str) else None
    # The registry stores ``action=None`` for tools that don't
    # dispatch on action; check both the keyed and unkeyed lookups.
    entry = _INDEX.get((tool_name, action)) or _INDEX.get((tool_name, None))
    if entry is None:
        return
    if _has_asset_refs(tool_input):
        return
    # See ``_MAX_ACTION_LOG_LEN`` — defensive truncation in case a
    # future ``(tool, None)`` registry entry lets an LLM-controlled
    # ``action`` value reach the structured-log shipper.
    safe_action = (
        action[:_MAX_ACTION_LOG_LEN] + "..."
        if action is not None and len(action) > _MAX_ACTION_LOG_LEN
        else action
    )
    logger.warning(
        "fact-producing tool action ran without asset_refs",
        extra={
            "tool": tool_name,
            "action": safe_action,
            "iteration": iteration,
            "expected": entry.hint,
        },
    )
