"""Run-level proof checks for ontology projection observability."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import REVIEW_STATUSES
from backend.modules.ontology.projection.runner import (
    DEFAULT_PROJECTION_STAGE_ORDER,
    PROJECTION_TRIGGER_EVENT,
    PROJECTION_TRIGGER_MANUAL,
    PROJECTION_TRIGGER_PIPELINE,
    PROJECTION_TRIGGER_SCHEDULED,
)

PROJECTION_TRIGGER_AGENT_COMMIT_ENTITY = "agent_commit_entity"
PROJECTION_TRIGGER_AGENT_COMMIT_RELATIONSHIP = "agent_commit_relationship"
PROJECTION_TRIGGER_AGENT_DOCUMENT_EXTRACTION = "agent_document_extraction"
PROJECTION_TRIGGER_DOCUMENT_EXTRACTION = "document_extraction"
PROJECTION_TRIGGER_MANUAL_ASSERTION = "manual_assertion"
PROJECTION_TRIGGER_REVIEW_DECISION = "review_decision"
PROJECTION_TRIGGER_TABULAR_ONTOLOGY = "tabular_ontology"

PROJECTION_TRIGGER_KINDS: frozenset[str] = frozenset(
    {
        PROJECTION_TRIGGER_EVENT,
        PROJECTION_TRIGGER_MANUAL,
        PROJECTION_TRIGGER_PIPELINE,
        PROJECTION_TRIGGER_SCHEDULED,
        PROJECTION_TRIGGER_AGENT_COMMIT_ENTITY,
        PROJECTION_TRIGGER_AGENT_COMMIT_RELATIONSHIP,
        PROJECTION_TRIGGER_AGENT_DOCUMENT_EXTRACTION,
        PROJECTION_TRIGGER_DOCUMENT_EXTRACTION,
        PROJECTION_TRIGGER_MANUAL_ASSERTION,
        PROJECTION_TRIGGER_REVIEW_DECISION,
        PROJECTION_TRIGGER_TABULAR_ONTOLOGY,
    }
)

PROJECTION_STAGE_STATUSES: frozenset[str] = frozenset(
    {"pending", "running", "completed", "completed_with_errors", "failed", "blocked", "skipped"}
)

PROJECTION_PROOF_STATUS_READY = "ready"
PROJECTION_PROOF_STATUS_INCOMPLETE = "incomplete"
PROJECTION_PROOF_STATUS_FAILED = "failed"

PROOF_CHECK_COVERED = "covered"
PROOF_CHECK_FAILED = "failed"
PROOF_CHECK_MISSING = "missing"


@dataclass(frozen=True)
class ProjectionProofInvariant:
    """Stable invariant name surfaced by the projection proof harness."""

    name: str
    label: str
    description: str


@dataclass(frozen=True)
class ProjectionProofCheck:
    """One evaluated run-level invariant."""

    name: str
    label: str
    status: str
    message: str


@dataclass(frozen=True)
class ProjectionProofReport:
    """Operator-facing proof status for one projection run."""

    status: str
    checks: tuple[ProjectionProofCheck, ...]

    @property
    def covered_invariant_names(self) -> tuple[str, ...]:
        return tuple(check.name for check in self.checks if check.status == PROOF_CHECK_COVERED)

    @property
    def failed_invariant_names(self) -> tuple[str, ...]:
        return tuple(check.name for check in self.checks if check.status == PROOF_CHECK_FAILED)

    @property
    def missing_invariant_names(self) -> tuple[str, ...]:
        return tuple(check.name for check in self.checks if check.status == PROOF_CHECK_MISSING)


PROJECTION_PROOF_INVARIANTS: tuple[ProjectionProofInvariant, ...] = (
    ProjectionProofInvariant(
        name="asset_boundary",
        label="Asset boundary",
        description=(
            "Run has source asset, source id, project id, projector id, trigger kind, "
            "write scope, and a materialization checkpoint when the source kind requires one."
        ),
    ),
    ProjectionProofInvariant(
        name="registered_trigger",
        label="Registered trigger",
        description="Run trigger kind is part of the projection trigger manifest.",
    ),
    ProjectionProofInvariant(
        name="registered_projector",
        label="Registered projector",
        description="Run projector id resolves to a registered projector manifest key.",
    ),
    ProjectionProofInvariant(
        name="stage_manifest",
        label="Stage manifest",
        description="Run uses the canonical ontology stage order.",
    ),
    ProjectionProofInvariant(
        name="stage_statuses",
        label="Stage statuses",
        description="Run has no unknown stages and every terminal run covers every stage.",
    ),
    ProjectionProofInvariant(
        name="graph_write_coverage",
        label="Graph write coverage",
        description="Graph-producing runs report graph write stage status.",
    ),
    ProjectionProofInvariant(
        name="review_state_audit",
        label="Review state audit",
        description="Proposal/review counts use the canonical review-state vocabulary.",
    ),
    ProjectionProofInvariant(
        name="profile_coverage",
        label="Profile coverage",
        description="Profile-producing runs report profile consolidation status.",
    ),
    ProjectionProofInvariant(
        name="cleanup_scope",
        label="Cleanup scope",
        description="Terminal runs report stale cleanup completion or an explicit skip reason.",
    ),
)

_INVARIANT_BY_NAME = {item.name: item for item in PROJECTION_PROOF_INVARIANTS}
_TERMINAL_RUN_STATUSES = {"completed", "completed_with_errors", "failed", "blocked"}
_TERMINAL_STAGE_STATUSES = {"completed", "completed_with_errors", "blocked", "skipped"}
_FAILED_RUN_TERMINAL_STAGE_STATUSES = _TERMINAL_STAGE_STATUSES | {"failed"}
_NON_TERMINAL_STAGE_STATUSES = {"pending", "running"}
_SOURCE_MATERIALIZATION_REQUIRED_KINDS = frozenset(
    {
        AssetKind.DATATABLE,
        AssetKind.DOCUMENT,
        AssetKind.TABULAR_ONTOLOGY_MAPPING,
    }
)
_SOURCE_MATERIALIZATION_OPTIONAL_TRIGGERS = frozenset(
    {
        PROJECTION_TRIGGER_AGENT_COMMIT_ENTITY,
        PROJECTION_TRIGGER_AGENT_COMMIT_RELATIONSHIP,
        PROJECTION_TRIGGER_MANUAL_ASSERTION,
        PROJECTION_TRIGGER_REVIEW_DECISION,
    }
)
_GRAPH_COUNT_KEYS = (
    "canonical_entities",
    "canonical_relationships",
    "entity_contributions",
    "relationship_contributions",
    "property_provenance",
)


def evaluate_projection_run_proof(
    run: OntologyProjectionRun,
    *,
    projector_registered: bool,
    counts: Mapping[str, Any] | None = None,
) -> ProjectionProofReport:
    """Evaluate the invariant coverage represented by a projection run row."""

    counts = counts or {}
    raw_stage_statuses = dict(run.stage_statuses or {})
    checks = (
        _asset_boundary_check(run),
        _registered_trigger_check(run),
        _registered_projector_check(projector_registered),
        _stage_manifest_check(run, raw_stage_statuses),
        _stage_statuses_check(run, raw_stage_statuses),
        _graph_write_coverage_check(raw_stage_statuses, counts),
        _review_state_audit_check(counts),
        _profile_coverage_check(raw_stage_statuses, counts),
        _cleanup_scope_check(run, raw_stage_statuses),
    )
    if any(check.status == PROOF_CHECK_FAILED for check in checks):
        status = PROJECTION_PROOF_STATUS_FAILED
    elif any(check.status == PROOF_CHECK_MISSING for check in checks):
        status = PROJECTION_PROOF_STATUS_INCOMPLETE
    else:
        status = PROJECTION_PROOF_STATUS_READY
    return ProjectionProofReport(status=status, checks=checks)


def _asset_boundary_check(run: OntologyProjectionRun) -> ProjectionProofCheck:
    missing: list[str] = []
    for field_name in (
        "project_id",
        "source_asset_kind",
        "source_asset_id",
        "trigger_kind",
        "projector_id",
        "write_scope",
    ):
        if not getattr(run, field_name):
            missing.append(field_name)
    source_kind: AssetKind | None = None
    try:
        source_kind = AssetKind(str(run.source_asset_kind))
    except ValueError:
        missing.append("source_asset_kind")
    try:
        uuid.UUID(str(run.source_asset_id))
    except ValueError:
        missing.append("source_asset_id")
    if missing:
        return _check("asset_boundary", PROOF_CHECK_FAILED, f"Missing {', '.join(missing)}")
    if _requires_source_materialization(run, source_kind) and not run.source_materialization_id:
        return _check(
            "asset_boundary",
            PROOF_CHECK_FAILED,
            (
                "Missing source_materialization_id for "
                f"{source_kind.value if source_kind else run.source_asset_kind} "
                f"{run.trigger_kind} projection"
            ),
        )
    return _check("asset_boundary", PROOF_CHECK_COVERED, "Projection run is source-bound")


def _registered_trigger_check(run: OntologyProjectionRun) -> ProjectionProofCheck:
    if run.trigger_kind not in PROJECTION_TRIGGER_KINDS:
        return _check(
            "registered_trigger",
            PROOF_CHECK_FAILED,
            f"Unknown trigger kind {run.trigger_kind!r}",
        )
    return _check("registered_trigger", PROOF_CHECK_COVERED, run.trigger_kind)


def _registered_projector_check(projector_registered: bool) -> ProjectionProofCheck:
    if not projector_registered:
        return _check("registered_projector", PROOF_CHECK_FAILED, "Projector key is not registered")
    return _check("registered_projector", PROOF_CHECK_COVERED, "Projector manifest resolved")


def _stage_manifest_check(
    run: OntologyProjectionRun,
    raw_stage_statuses: Mapping[str, Any],
) -> ProjectionProofCheck:
    raw_order = (run.metadata_json or {}).get("projection_stage_order")
    if isinstance(raw_order, list):
        order = tuple(str(item) for item in raw_order if isinstance(item, str) and item)
        if order == DEFAULT_PROJECTION_STAGE_ORDER:
            return _check("stage_manifest", PROOF_CHECK_COVERED, "Canonical stage order recorded")
        return _check(
            "stage_manifest", PROOF_CHECK_FAILED, "Run recorded a non-canonical stage order"
        )
    if set(DEFAULT_PROJECTION_STAGE_ORDER).issubset(raw_stage_statuses):
        return _check("stage_manifest", PROOF_CHECK_COVERED, "Canonical stage order inferred")
    return _check("stage_manifest", PROOF_CHECK_MISSING, "projection_stage_order is not recorded")


def _stage_statuses_check(
    run: OntologyProjectionRun,
    raw_stage_statuses: Mapping[str, Any],
) -> ProjectionProofCheck:
    unknown_stages = sorted(set(raw_stage_statuses) - set(DEFAULT_PROJECTION_STAGE_ORDER))
    if unknown_stages:
        return _check(
            "stage_statuses",
            PROOF_CHECK_FAILED,
            f"Unknown stages: {', '.join(unknown_stages)}",
        )
    invalid_statuses = [
        f"{stage}:{_stage_status(raw)}"
        for stage, raw in raw_stage_statuses.items()
        if _stage_status(raw) not in PROJECTION_STAGE_STATUSES
    ]
    if invalid_statuses:
        return _check(
            "stage_statuses",
            PROOF_CHECK_FAILED,
            f"Unknown stage statuses: {', '.join(invalid_statuses)}",
        )
    if run.status in _TERMINAL_RUN_STATUSES:
        missing = sorted(set(DEFAULT_PROJECTION_STAGE_ORDER) - set(raw_stage_statuses))
        if missing:
            return _check(
                "stage_statuses",
                PROOF_CHECK_MISSING,
                f"Terminal run is missing stages: {', '.join(missing)}",
            )
        allowed_terminal_statuses = (
            _FAILED_RUN_TERMINAL_STAGE_STATUSES
            if run.status == "failed"
            else _TERMINAL_STAGE_STATUSES
        )
        non_terminal = [
            f"{stage}:{_stage_status(raw)}"
            for stage, raw in raw_stage_statuses.items()
            if _stage_status(raw) not in allowed_terminal_statuses
        ]
        if non_terminal:
            return _check(
                "stage_statuses",
                PROOF_CHECK_FAILED,
                f"Terminal run has non-terminal stages: {', '.join(sorted(non_terminal))}",
            )
    return _check("stage_statuses", PROOF_CHECK_COVERED, "Stage statuses are canonical")


def _graph_write_coverage_check(
    raw_stage_statuses: Mapping[str, Any],
    counts: Mapping[str, Any],
) -> ProjectionProofCheck:
    has_graph_output = any(_count(counts.get(key)) > 0 for key in _GRAPH_COUNT_KEYS)
    graph_status = _stage_status(raw_stage_statuses.get("graph_writes"))
    if has_graph_output and graph_status not in {"completed", "completed_with_errors"}:
        return _check(
            "graph_write_coverage",
            PROOF_CHECK_FAILED,
            "Graph output exists without a completed graph_writes stage",
        )
    if graph_status == "failed":
        return _check(
            "graph_write_coverage",
            PROOF_CHECK_FAILED,
            "graph_writes stage failed",
        )
    if graph_status in _NON_TERMINAL_STAGE_STATUSES:
        return _check(
            "graph_write_coverage",
            PROOF_CHECK_MISSING,
            f"graph_writes={graph_status}",
        )
    if graph_status:
        return _check("graph_write_coverage", PROOF_CHECK_COVERED, f"graph_writes={graph_status}")
    return _check("graph_write_coverage", PROOF_CHECK_MISSING, "graph_writes stage is not recorded")


def _review_state_audit_check(counts: Mapping[str, Any]) -> ProjectionProofCheck:
    proposals = counts.get("proposals") or {}
    if not isinstance(proposals, Mapping):
        return _check("review_state_audit", PROOF_CHECK_FAILED, "Proposal counts are not a map")
    unknown = sorted(str(status) for status in proposals if str(status) not in REVIEW_STATUSES)
    if unknown:
        return _check(
            "review_state_audit",
            PROOF_CHECK_FAILED,
            f"Unknown review states: {', '.join(unknown)}",
        )
    return _check("review_state_audit", PROOF_CHECK_COVERED, "Review states are canonical")


def _profile_coverage_check(
    raw_stage_statuses: Mapping[str, Any],
    counts: Mapping[str, Any],
) -> ProjectionProofCheck:
    profile_status = _stage_status(raw_stage_statuses.get("profile_consolidation"))
    if _count(counts.get("entity_profiles")) > 0 and profile_status not in {
        "completed",
        "completed_with_errors",
    }:
        return _check(
            "profile_coverage",
            PROOF_CHECK_FAILED,
            "Entity profiles exist without completed profile consolidation",
        )
    if profile_status == "failed":
        return _check(
            "profile_coverage",
            PROOF_CHECK_FAILED,
            "profile_consolidation stage failed",
        )
    if profile_status in _NON_TERMINAL_STAGE_STATUSES:
        return _check(
            "profile_coverage",
            PROOF_CHECK_MISSING,
            f"profile_consolidation={profile_status}",
        )
    if profile_status:
        return _check(
            "profile_coverage",
            PROOF_CHECK_COVERED,
            f"profile_consolidation={profile_status}",
        )
    return _check(
        "profile_coverage",
        PROOF_CHECK_MISSING,
        "profile_consolidation stage is not recorded",
    )


def _cleanup_scope_check(
    run: OntologyProjectionRun,
    raw_stage_statuses: Mapping[str, Any],
) -> ProjectionProofCheck:
    cleanup_status = _stage_status(raw_stage_statuses.get("stale_cleanup"))
    if run.status in _TERMINAL_RUN_STATUSES and cleanup_status not in {"completed", "skipped"}:
        return _check(
            "cleanup_scope",
            PROOF_CHECK_FAILED,
            "Terminal run lacks completed or explicitly skipped stale cleanup",
        )
    if cleanup_status:
        return _check("cleanup_scope", PROOF_CHECK_COVERED, f"stale_cleanup={cleanup_status}")
    return _check("cleanup_scope", PROOF_CHECK_MISSING, "stale_cleanup stage is not recorded")


def _check(name: str, status: str, message: str) -> ProjectionProofCheck:
    invariant = _INVARIANT_BY_NAME[name]
    return ProjectionProofCheck(
        name=invariant.name,
        label=invariant.label,
        status=status,
        message=message,
    )


def _stage_status(raw: Any) -> str | None:
    if isinstance(raw, Mapping):
        status = raw.get("status")
        if isinstance(status, str) and status.strip():
            return status.strip()
    return None


def _count(raw: Any) -> int:
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


def _requires_source_materialization(
    run: OntologyProjectionRun,
    source_kind: AssetKind | None,
) -> bool:
    if source_kind not in _SOURCE_MATERIALIZATION_REQUIRED_KINDS:
        return False
    if run.trigger_kind in _SOURCE_MATERIALIZATION_OPTIONAL_TRIGGERS:
        return False
    return True


__all__ = [
    "PROJECTION_PROOF_INVARIANTS",
    "PROJECTION_PROOF_STATUS_FAILED",
    "PROJECTION_PROOF_STATUS_INCOMPLETE",
    "PROJECTION_PROOF_STATUS_READY",
    "PROJECTION_STAGE_STATUSES",
    "PROJECTION_TRIGGER_AGENT_COMMIT_ENTITY",
    "PROJECTION_TRIGGER_AGENT_COMMIT_RELATIONSHIP",
    "PROJECTION_TRIGGER_AGENT_DOCUMENT_EXTRACTION",
    "PROJECTION_TRIGGER_DOCUMENT_EXTRACTION",
    "PROJECTION_TRIGGER_KINDS",
    "PROJECTION_TRIGGER_MANUAL_ASSERTION",
    "PROJECTION_TRIGGER_REVIEW_DECISION",
    "PROJECTION_TRIGGER_TABULAR_ONTOLOGY",
    "PROOF_CHECK_COVERED",
    "PROOF_CHECK_FAILED",
    "PROOF_CHECK_MISSING",
    "ProjectionProofCheck",
    "ProjectionProofInvariant",
    "ProjectionProofReport",
    "evaluate_projection_run_proof",
]
