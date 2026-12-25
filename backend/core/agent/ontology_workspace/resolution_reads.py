"""Entity-resolution reads for the Ontology Studio query tool.

Resolution produces two things an agent has to be able to look at: the review
band (proposed pairs somebody still has to judge) and the run diagnostics that
explain why a run merged what it merged. Both are large, so every payload here
is bounded, and every value that does not fit is named in the payload rather
than dropped quietly: a silently shortened diagnostic reads exactly like a
clean run.
"""

from __future__ import annotations

import uuid
from typing import Any, Mapping

from sqlmodel import col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_STATUSES,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
)
from backend.modules.ontology.identity_resolution.runs.operational_reads import (
    resolution_run_payload as _resolution_run_payload,
)
from backend.modules.ontology.identity_resolution.runs.run_warnings import (
    resolution_run_warnings,
)

from .resolution_payload_bounds import _bounded, _cycle_summary, _rendered_length
from .shared import _lookahead_rows, _uuid

# Per-value ceiling for a decision snapshot field. A snapshot carries the whole
# entity, properties and source documents included, so an unbounded review page
# would be dominated by two entities nobody asked to see in full.
_SNAPSHOT_VALUE_CHARS = 400
# Per-branch ceiling for a run diagnostic, in rendered characters. The
# candidate summary gets the largest share because it carries the per-lane
# recall signals (oversized_blocks, truncation, embedding coverage) a reader
# has to see before believing a run's outcome.
_DIAGNOSTIC_BUDGETS: dict[str, int] = {
    "candidate_summary": 8_000,
    "activation_gate": 3_000,
    "resolution_stage_timings_sec": 2_000,
}

DECISION_LIMIT_DEFAULT = 25
DECISION_LIMIT_MAX = 100


def _entity_brief(snapshot: Mapping[str, Any] | None) -> dict[str, Any]:
    """The three fields a reader needs to recognise one side of the pair."""

    data = dict(snapshot or {})
    return {
        "id": data.get("id"),
        "name": data.get("canonical_name"),
        "entity_type": data.get("entity_type"),
    }


def _bounded_snapshot(snapshot: Mapping[str, Any] | None) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    oversized: list[str] = []
    for key, value in dict(snapshot or {}).items():
        if _rendered_length(value) > _SNAPSHOT_VALUE_CHARS:
            oversized.append(str(key))
            continue
        payload[str(key)] = value
    if oversized:
        payload["oversized_fields_omitted"] = oversized
    return payload


def _snapshot_entity_id(data: Mapping[str, Any]) -> "uuid.UUID | None":
    """The entity id a frozen snapshot names, or None if it names none."""
    raw = data.get("id")
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _endpoint_ids(row: EntityResolutionDecision) -> tuple["uuid.UUID | None", "uuid.UUID | None"]:
    """The live record each side of a pair names, preferring the stored column."""
    return (
        row.source_entity_id or _snapshot_entity_id(dict(row.source_entity_snapshot or {})),
        row.candidate_entity_id or _snapshot_entity_id(dict(row.candidate_entity_snapshot or {})),
    )


def _disclosed_snapshot(
    snapshot: Mapping[str, Any] | None, entity_id: "uuid.UUID", view: Mapping[str, Any]
) -> dict[str, Any]:
    """A frozen snapshot limited to what the agent may disclose about its record today.

    A snapshot copies the record at proposal time, so its property values are
    shown only for fields the person may still read on the live record and the
    ``agent`` operation does not withhold. The context summary is never part of
    a snapshot, and every other field is the record's identity.
    """
    data = dict(snapshot or {})
    if not data:
        return {}
    disclosed = set(view.get("properties") or {})
    payload = {key: value for key, value in data.items() if key != "properties"}
    payload["id"] = str(entity_id)
    if "properties" in data:
        payload["properties"] = {
            key: value
            for key, value in dict(data.get("properties") or {}).items()
            if key in disclosed
        }
    return payload


def _decision_row(
    row: EntityResolutionDecision,
    candidate: Any,
    *,
    source_snapshot: dict[str, Any],
    candidate_snapshot: dict[str, Any],
    evidence_disclosed: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": str(row.id),
        "status": row.status,
        "entity_type_name": row.entity_type_name,
        "pair_key": row.pair_key,
        "predicted_outcome": row.predicted_outcome,
        "predicted_confidence": row.predicted_confidence,
        "source_entity": _entity_brief(source_snapshot),
        "candidate_entity": _entity_brief(candidate_snapshot),
        "source_entity_snapshot": _bounded_snapshot(source_snapshot),
        "candidate_entity_snapshot": _bounded_snapshot(candidate_snapshot),
        "source_kind": row.source_kind,
        "evidence_label": row.evidence_label,
        "evidence_value": row.evidence_value if evidence_disclosed else None,
        "protected": row.protected,
        "resolution_run_id": (str(row.resolution_run_id) if row.resolution_run_id else None),
        "resolved_outcome": row.resolved_outcome,
        "resolution_disposition": row.resolution_disposition,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decision_note": row.decision_note,
        "updated_at": row.updated_at.isoformat(),
    }
    if candidate is not None:
        payload["candidate"] = {
            "id": str(candidate.id),
            "score": candidate.score,
            "action": candidate.action,
            "explanation": candidate.explanation,
            "source_kind": candidate.source_kind,
        }
    return payload


def _disclosed_evidence(
    session: Any,
    project_id: "uuid.UUID",
    decisions: list[EntityResolutionDecision],
    endpoints: Mapping["uuid.UUID", tuple["uuid.UUID | None", "uuid.UUID | None"]],
) -> set["uuid.UUID"]:
    """Decisions whose shared identifier value the agent may repeat.

    The value is an identifier both records claim. It is disclosed only when
    the person can read that live claim on both records and the ``agent``
    operation withholds the identifier's field on neither.
    """
    from sqlalchemy import text

    from backend.core.agent.agent_disclosure import agent_withheld_fields
    from backend.modules.assets.types import AssetKind

    claimed = [row for row in decisions if row.evidence_label and row.evidence_value]
    ids = {entity_id for row in claimed for entity_id in endpoints[row.id] if entity_id}
    if not ids:
        return set()
    readable = {
        (entity_id, namespace, value)
        for entity_id, namespace, value in session.execute(
            text(
                "SELECT entity_id, namespace_name, normalized_value FROM entity_identifier_claims "
                "WHERE project_id = :project AND entity_id = ANY(:ids) AND revoked_at IS NULL"
            ),
            {"project": project_id, "ids": list(ids)},
        )
    }
    withheld = agent_withheld_fields(session, project_id, AssetKind.ENTITY, ids)
    return {
        row.id
        for row in claimed
        if all(
            entity_id is not None
            and (entity_id, row.evidence_label, row.evidence_value) in readable
            and row.evidence_label not in withheld.get(entity_id, frozenset())
            for entity_id in endpoints[row.id]
        )
    }


def _disclosed_decision_rows(
    session: Any, project_id: "uuid.UUID", decisions: list[EntityResolutionDecision], *, user
) -> tuple[list[dict[str, Any]], dict]:
    """Rows for the decisions whose two records the agent may disclose, in order.

    A pair with either side unreadable, agent-denied or no longer stored is
    left out entirely, so a withheld record looks exactly like a missing one.
    """
    from backend.api.admin_entity.resolution import _candidates_by_decision
    from backend.api.admin_entity.resolution_run_cross_project import readable_decisions
    from backend.core.agent.agent_disclosure import agent_entity_views
    from backend.modules.ontology.identity_resolution.decision_result_access import (
        require_candidate_model_reads,
    )

    # A cross-project pair names another project's record: the person must read it there.
    decisions = readable_decisions(session, decisions, user=user)
    endpoints = {row.id: _endpoint_ids(row) for row in decisions}
    ids = {entity_id for pair in endpoints.values() for entity_id in pair if entity_id}
    entities = (
        session.exec(select(Entity).where(col(Entity.id).in_(list(ids)))).all() if ids else []
    )
    views = agent_entity_views(session, project_id, entities)
    admitted = [
        row
        for row in decisions
        if all(entity_id is not None and entity_id in views for entity_id in endpoints[row.id])
    ]
    candidates = _candidates_by_decision(session, admitted)
    require_candidate_model_reads(session, list(candidates.values()), user=user)
    evidence = _disclosed_evidence(session, project_id, admitted, endpoints)
    rows = []
    for row in admitted:
        source_id, candidate_id = endpoints[row.id]
        assert source_id is not None and candidate_id is not None
        rows.append(
            _decision_row(
                row,
                candidates.get(row.id),
                source_snapshot=_disclosed_snapshot(
                    row.source_entity_snapshot, source_id, views[source_id]
                ),
                candidate_snapshot=_disclosed_snapshot(
                    row.candidate_entity_snapshot, candidate_id, views[candidate_id]
                ),
                evidence_disclosed=row.id in evidence,
            )
        )
    require_candidate_model_reads(session, list(candidates.values()), user=user)
    return rows, candidates


def _run_detail_payload(run: EntityResolutionRun) -> dict[str, Any]:
    """One run plus the diagnostics the list view deliberately drops.

    Lifts the two counts that make a terminal status a lie: a blocked
    activation gate merges nothing, and blind entities mean the embedding
    frontier never compared part of the corpus.
    """

    counts = dict(run.counts or {})
    metadata = dict(run.metadata_json or {})
    diagnostics = {
        key: _bounded(metadata[key], budget=budget)
        for key, budget in _DIAGNOSTIC_BUDGETS.items()
        if key in metadata
    }
    cycle = metadata.get("resolution_cycle")
    if isinstance(cycle, Mapping):
        diagnostics["resolution_cycle"] = _cycle_summary(cycle)
    blocked = bool(counts.get("activation_gate_blocked"))
    blind = int(counts.get("embedding_ann_blind_entities") or 0)
    warnings = resolution_run_warnings(run)
    return {
        **_resolution_run_payload(run),
        "activation_gate_blocked": blocked,
        "activation_gate_status": counts.get("activation_gate_status"),
        "embedding_ann_blind_entities": blind,
        "warnings": warnings,
        "diagnostics": diagnostics,
        "diagnostics_bounded": True,
        "diagnostics_note": (
            "metadata_json is reported as a bounded subset: candidate_summary, "
            "activation_gate, resolution_stage_timings_sec, and a per-pass summary of "
            "resolution_cycle. Anything left out is named where it was left out "
            "(omitted_keys, omitted_item_count, earliest_passes_omitted, "
            "text_preview with full_length_chars)."
        ),
    }


def _scoped_run_statement(project: Project):
    """Runs for this project under the project's tenant.

    Branch scope is ambient: the session's statement hook adds the branch
    predicate, so writing one here would be a second copy that can drift.
    """

    stmt = select(EntityResolutionRun).where(col(EntityResolutionRun.project_id) == project.id)
    if project.tenant_id is None:
        return stmt.where(col(EntityResolutionRun.tenant_id).is_(None))
    return stmt.where(col(EntityResolutionRun.tenant_id) == project.tenant_id)


class ResolutionQueryMixin:
    """Read-only resolution actions for ``QueryOntologyWorkspaceTool``.

    Every method here reads; none of them writes. The tool reports
    ``is_read_only()`` on that basis.
    """

    _session_factory: Any
    _project_id: Any
    _auth_user: Any
    _require_read_access: Any

    def _list_resolution_runs(self, *, limit: int, offset: int) -> dict[str, Any]:
        with self._session_factory() as session:
            project = self._require_read_access(session)
            stmt = (
                _scoped_run_statement(project)
                .order_by(col(EntityResolutionRun.created_at).desc())
                .offset(offset)
                .limit(limit + 1)
            )
            runs = session.scalars(stmt).all()
            withheld = require_resolution_run_model_reads(
                session, runs, user=self._auth_user, allow_operational=True
            )
            rows = [
                _resolution_run_payload(row, operational_only=row.id in withheld) for row in runs
            ]
            withheld |= require_resolution_run_model_reads(
                session, runs, user=self._auth_user, allow_operational=True
            )
            if withheld:
                rows = [
                    _resolution_run_payload(row, operational_only=row.id in withheld)
                    for row in runs
                ]
            return _lookahead_rows(rows, offset=offset, limit=limit)

    def _get_resolution_run_detail(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        run_id = _uuid(tool_input.get("run_id"), "run_id")
        with self._session_factory() as session:
            project = self._require_read_access(session)
            run = session.scalars(
                _scoped_run_statement(project).where(col(EntityResolutionRun.id) == run_id)
            ).one_or_none()
            if run is None:
                raise ValueError(f"resolution run {run_id} not found in this project")
            require_resolution_run_model_reads(session, [run], user=self._auth_user)
            payload = _run_detail_payload(run)
            require_resolution_run_model_reads(session, [run], user=self._auth_user)
            return payload

    def _list_resolution_decisions(
        self,
        *,
        status: str,
        entity_type_name: str | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        """The review band, backed by the same read model as the admin route.

        ``list_decisions`` owns the tenant predicate and the live-endpoint join
        that keeps a proposed pair out of the queue once either side is gone.
        Pairs the agent may not disclose never shorten a page: further rows are
        read until the page is full, and offsets index the unfiltered queue.
        """

        from backend.modules.ontology.identity_resolution.decision_result_access import (
            require_candidate_model_reads,
            require_decision_model_reads,
        )
        from backend.modules.ontology.resolution import list_decisions

        if status not in RESOLUTION_DECISION_STATUSES:
            raise ValueError(
                f"status must be one of {', '.join(sorted(RESOLUTION_DECISION_STATUSES))}"
            )
        with self._session_factory() as session:
            project = self._require_read_access(session)
            rows: list[dict[str, Any]] = []
            consumed: list[EntityResolutionDecision] = []
            selected_candidates = []
            cursor = next_offset = offset
            has_more = False
            while True:
                batch = list_decisions(
                    session,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    status=status,
                    entity_type_name=entity_type_name,
                    offset=cursor,
                    limit=limit + 1,
                )
                require_decision_model_reads(session, batch, user=self._auth_user)
                disclosed_rows, candidates = _disclosed_decision_rows(
                    session, project.id, batch, user=self._auth_user
                )
                disclosed = {row["id"]: row for row in disclosed_rows}
                for index, decision in enumerate(batch):
                    row = disclosed.get(str(decision.id))
                    if row is None:
                        continue
                    if len(rows) == limit:
                        has_more = True
                        break
                    rows.append(row)
                    consumed.append(decision)
                    if decision.id in candidates:
                        selected_candidates.append(candidates[decision.id])
                    next_offset = cursor + index + 1
                if has_more or len(batch) <= limit:
                    break
                cursor += len(batch)
            require_decision_model_reads(session, consumed, user=self._auth_user)
            require_candidate_model_reads(session, selected_candidates, user=self._auth_user)
            return {
                "render_hint": "table",
                "rows": rows,
                "row_count": len(rows),
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "status": status,
                "entity_type_name": entity_type_name,
            }


__all__ = [
    "DECISION_LIMIT_DEFAULT",
    "DECISION_LIMIT_MAX",
    "ResolutionQueryMixin",
    "_resolution_run_payload",
]
