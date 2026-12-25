"""Reviewed entity-resolution decision service.

Candidate generation lives in the contract-backed identity-resolution pipeline.
This module owns the review state machine and merge audit trail only.

This module is a re-export shim: errors live in ``decision_errors``, proposal
creation in ``decision_proposals``, read-side queries and queue maintenance in
``decision_queries``, and accept/reject in ``decision_merge``. Import from
any of the four; all are re-exported here for backward compatibility.
"""

from __future__ import annotations

import logging

import backend.modules.ontology.resolution.helpers as helpers
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
    ResolutionDecisionError,
    ResolutionDecisionNotFoundError,
)
from backend.modules.ontology.resolution.decision_merge import (
    AcceptedResolutionDecision,
    accept_decision,
    finalize_insufficient_context,
    reject_decision,
)
from backend.modules.ontology.resolution.decision_proposals import (
    record_manual_merge_decision,
    record_resolution_decision_pair,
    resolution_pair_key,
)
from backend.modules.ontology.resolution.decision_queries import (
    decision_stats,
    get_decision,
    list_decisions,
    supersede_stale_open_decisions,
)

logger = logging.getLogger(__name__)
list_merge_history = helpers.list_merge_history_records

__all__ = [
    "AcceptedResolutionDecision",
    "InvalidResolutionDecisionError",
    "ResolutionDecisionError",
    "ResolutionDecisionNotFoundError",
    "accept_decision",
    "decision_stats",
    "finalize_insufficient_context",
    "get_decision",
    "list_decisions",
    "list_merge_history",
    "record_manual_merge_decision",
    "record_resolution_decision_pair",
    "reject_decision",
    "resolution_pair_key",
    "supersede_stale_open_decisions",
]
