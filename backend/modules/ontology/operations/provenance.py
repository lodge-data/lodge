"""Assemble the decision-provenance chain behind a proposed operation.

The point of an operational automation is that every hop is a governed action
on an operational object, so the chain that led to a proposed action is
*already persisted* -- we just render it. For an operation proposed by an
automation, the chain is the run's node executions ordered by the definition's
dependency graph, truncated to the proposing node's upstream ancestry: the
operator sees the steps (e.g. find -> resolve -> draft -> propose) that produced
the action, each with what it did and the evidence it emitted, plus the depth
(a one-hop flag vs. a several-hop downstream trace). Agent- and user-proposed
operations return a lighter origin summary. Read-only; reuses persisted
run/node/event/lineage data -- no new capture required for the pipeline path.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, desc, select

from backend.models.pipelines.definitions import ManagedPipelineNode
from backend.models.pipelines.runs import (
    ManagedPipelineRun,
    ManagedPipelineRunEvent,
    ManagedPipelineRunNode,
)


def _humanize(node_key: str) -> str:
    # node_key looks like "agent-find_wisconsin_large_uncontacted_churches".
    label = node_key.split("-", 1)[-1] if "-" in node_key else node_key
    return label.replace("_", " ").strip().capitalize() or node_key


# (node_type, count-keys-in-priority-order, verb, noun) for turning a node's
# structured counts into a chain step's result line. The keys are the vocabulary
# the pipeline runtimes persist in ``ManagedPipelineRunNode.counts`` (under
# backend/modules/managed_pipelines/): ``entities`` (ontology_operation_runtime),
# ``operation_runs``, ``row_count`` /
# ``output_count`` (operation_runtime, datatable_materialization), ``rows``
# (enrichment_runtime). A node_type of ``None`` is the catch-all. A renamed key
# just misses here and falls through to the generic status word, never a wrong
# number. The last row's keys also serve as the fallback for the typed rows.
_COUNT_PHRASINGS = (
    ("function_run", ("row_count", "output_count", "operation_runs"), "Produced", "result"),
    (None, ("entities", "row_count", "output_count", "rows"), "Matched", "record"),
)


def _counts_summary(run_node: ManagedPipelineRunNode) -> str | None:
    """A one-line 'what this step produced', derived from the node's structured
    counts so a chain step states its result (e.g. "Matched 90 records",
    "Proposed 1 action") instead of a bare "Completed". Bools are skipped so a
    flag like ``test_run`` is never read as a count."""
    counts = run_node.counts or {}
    node_type = run_node.node_type or ""
    for want_type, keys, verb, noun in _COUNT_PHRASINGS:
        if want_type is not None and want_type != node_type:
            continue
        for key in keys:
            value = counts.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                continue
            return f"{verb} {value} {noun}{'' if value == 1 else 's'}"
    return None


def _pluralize(noun: str) -> str:
    """Naive plural for an entity-type noun ("staffing post" -> "staffing
    posts"). Handles the common English endings; good enough for type-name
    display, and the count beside it already signals plurality."""
    noun = noun.strip()
    if not noun:
        return noun
    if noun.endswith(("s", "x", "z", "ch", "sh")):
        return noun + "es"
    if noun.endswith("y") and noun[-2:-1] not in "aeiou":
        return noun[:-1] + "ies"
    return noun + "s"


def _first_clause(text: str, limit: int = 160) -> str:
    """First sentence of ``text``, capped to ``limit`` chars on a word boundary."""
    sentence = text.split(". ", 1)[0].strip().rstrip(".")
    if len(sentence) <= limit:
        return sentence
    return sentence[:limit].rsplit(" ", 1)[0] + "…"


def _query_summary(
    def_node: ManagedPipelineNode | None, run_node: ManagedPipelineRunNode
) -> str | None:
    """For an ``ontology_query`` step, say what it looked for and how much it
    found, from the query config: the entity type(s), any object-state filter,
    and the matched count -- e.g. "90 ticket price zones (lagging)" instead of a
    bare "Matched 90 records"."""
    if def_node is None or def_node.node_type != "ontology_query":
        return None
    config = def_node.config or {}
    entity_types = [str(t) for t in (config.get("entity_types") or []) if t]
    if not entity_types:
        return None
    noun = " / ".join(_pluralize(t.replace("_", " ")) for t in entity_types)
    matched = (run_node.counts or {}).get("entities")
    summary = (
        f"{matched} {noun}" if isinstance(matched, int) and not isinstance(matched, bool) else noun
    )
    states = [str(v) for v in ((config.get("object_state") or {}).get("values") or []) if v]
    if states:
        summary += f" ({', '.join(states)})"
    return summary


def _function_finding(run_node: ManagedPipelineRunNode) -> str | None:
    """For a ``function_run`` step, the authored rationale it emitted on its
    first output row -- the actual reasoning behind what it produced -- trimmed
    to one concise line. A proposing step is excluded: its rationale is
    already shown in full on the review card, so the chain need not repeat it."""
    if run_node.node_type != "function_run":
        return None
    for asset in run_node.output_assets or []:
        rows = asset.get("preview_rows") or asset.get("rows") or []
        for row in rows:
            rationale = str(((row or {}).get("parameters") or {}).get("rationale") or "").strip()
            if rationale:
                return _first_clause(rationale)
    return None


def _node_decision(
    session: Session,
    *,
    run_id: uuid.UUID,
    node_key: str,
    run_node: ManagedPipelineRunNode,
    def_node: ManagedPipelineNode | None = None,
) -> str:
    """Best available 'what this step did/decided', richest source first."""
    events = session.exec(
        select(ManagedPipelineRunEvent)
        .where(ManagedPipelineRunEvent.run_id == run_id)
        .where(ManagedPipelineRunEvent.node_key == node_key)
        .order_by(desc(col(ManagedPipelineRunEvent.emitted_at)))
        .limit(8)
    ).all()
    for event in events:
        payload = event.payload or {}
        message = str(payload.get("message") or "").strip()
        if message:
            return message
        phase_label = str(payload.get("phase_label") or "").strip()
        if phase_label:
            return phase_label
    if run_node.skipped_reason:
        return f"Skipped: {run_node.skipped_reason}"
    query = _query_summary(def_node, run_node)
    if query:
        return query
    finding = _function_finding(run_node)
    if finding:
        return finding
    counts = run_node.counts or {}
    label = str(counts.get("phase_label") or "").strip()
    if label:
        return label
    summary = _counts_summary(run_node)
    if summary:
        return summary
    return {
        "succeeded": "Completed",
        "running": "Running",
        "awaiting_approval": "Awaiting approval",
        "failed": "Failed",
        "pending": "Pending",
    }.get(run_node.status, run_node.status)


def _pipeline_chain(session: Session, run: Any) -> dict:
    pipeline_run = session.get(ManagedPipelineRun, run.managed_pipeline_run_id)
    proposing = (
        session.get(ManagedPipelineRunNode, run.managed_pipeline_run_node_id)
        if run.managed_pipeline_run_node_id is not None
        else None
    )
    if pipeline_run is None or proposing is None:
        return _fallback("automation", "Proposed by a pipeline run.")
    # Defense-in-depth: only render the pipeline chain when it belongs to the
    # same project/tenant the caller was authorized against for this run.
    if pipeline_run.project_id != run.project_id or pipeline_run.tenant_id != run.tenant_id:
        return _fallback("automation", "Proposed by a pipeline run.")

    run_nodes = {
        node.node_key: node
        for node in session.exec(
            select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == pipeline_run.id)
        ).all()
    }
    def_nodes = {
        node.node_key: node
        for node in session.exec(
            select(ManagedPipelineNode).where(
                ManagedPipelineNode.definition_id == pipeline_run.definition_id
            )
        ).all()
    }

    # Walk the proposing node's transitive upstream ancestry via dependencies.
    ordered_keys: list[str] = []
    seen: set[str] = set()

    def visit(node_key: str) -> None:
        if node_key in seen:
            return
        seen.add(node_key)
        def_node = def_nodes.get(node_key)
        for dep in (def_node.dependencies if def_node else []) or []:
            dep_key = str(dep.get("node_key") or "")
            if dep_key:
                visit(dep_key)
        ordered_keys.append(node_key)  # post-order => upstream first

    visit(proposing.node_key)

    steps: list[dict] = []
    for node_key in ordered_keys:
        run_node = run_nodes.get(node_key)
        def_node = def_nodes.get(node_key)
        label = (def_node.display_name if def_node else None) or _humanize(node_key)
        evidence = (run_node.output_assets or []) if run_node is not None else []
        kind = (
            run_node.node_type
            if run_node is not None
            else (def_node.node_type if def_node else "step")
        )
        steps.append(
            {
                "node_key": node_key,
                "label": label,
                "kind": kind,
                "decision": (
                    _node_decision(
                        session,
                        run_id=pipeline_run.id,
                        node_key=node_key,
                        run_node=run_node,
                        def_node=def_node,
                    )
                    if run_node is not None
                    else "Did not run"
                ),
                "status": run_node.status if run_node is not None else "unknown",
                "evidence_count": len(evidence),
            }
        )

    return {
        "origin": "automation",
        "summary": (
            f"Proposed by the '{pipeline_run.definition_id}' pipeline after {len(steps)} step(s)."
        ),
        "steps": steps,
        # Depth = upstream hops before the proposing step (0 = one-shot flag).
        "depth": max(len(steps) - 1, 0),
    }


def _agent_chain(session: Session, run: Any) -> dict:
    """Agent-proposed: the durable rationale (captured at propose time, if any)
    plus the evidence it cited. The full transcript lives on the conversation;
    v1 surfaces the rationale + evidence rather than re-parsing it."""
    rationale = _proposed_rationale(session, run)
    evidence = list(run.source_refs or [])
    steps: list[dict] = []
    if rationale:
        steps.append(
            {
                "node_key": "agent_rationale",
                "label": "Agent decision",
                "kind": "agent",
                "decision": rationale,
                "status": "succeeded",
                "evidence_count": len(evidence),
            }
        )
    return {
        "origin": "agent",
        "summary": rationale or "Proposed by the agent from cited evidence.",
        "steps": steps,
        "evidence": evidence,
        "depth": 0,
    }


def _proposed_rationale(session: Session, run: Any) -> str | None:
    """The rationale captured on the 'created' operation event, if present."""
    from backend.modules.ontology.operations.run_queries import operation_events_for_run

    for event in operation_events_for_run(session, run_id=run.id, tenant_id=run.tenant_id):
        payload = getattr(event, "payload", None) or {}
        text = str(payload.get("rationale") or "").strip()
        if text:
            return text
    return None


def _fallback(origin: str, summary: str) -> dict:
    return {"origin": origin, "summary": summary, "steps": [], "depth": 0}


def build_operation_provenance_chain(session: Session, *, run: Any) -> dict:
    """Return the decision-provenance chain for one operation run.

    Shape: ``{origin, summary, steps: [{label, decision, kind, status,
    evidence_count}], depth, evidence?}``. ``depth`` is the number of upstream
    hops before the proposing step, so the UI can flag one-shot vs. multi-hop.
    """
    if run.managed_pipeline_run_id is not None:
        return _pipeline_chain(session, run)
    if run.proposed_by_kind == "agent":
        return _agent_chain(session, run)
    return _fallback("manual", "Created directly by an operator.")
