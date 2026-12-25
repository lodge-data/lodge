"""Shared identity-resolution model constants."""

IDENTIFIER_CLAIM_VALID = "valid"
IDENTIFIER_CLAIM_INVALID = "invalid"
IDENTIFIER_CLAIM_UNVALIDATED = "unvalidated"
IDENTIFIER_CLAIM_STATUSES: tuple[str, ...] = (
    IDENTIFIER_CLAIM_VALID,
    IDENTIFIER_CLAIM_INVALID,
    IDENTIFIER_CLAIM_UNVALIDATED,
)

# Name-rule decisions. A rule is a per-project statement about ONE canonical
# name within ONE entity type, approved by an operator or an agent on their
# behalf.
#
# `same_entity` means every record carrying that exact normalized name denotes
# the same thing, so the group merges deterministically and never reaches the
# adjudicator. In an archive corpus "CIA" is that; the model is being asked the same
# near-tautology tens of thousands of times.
#
# `adjudicate` is the explicit rejection, and it is not a no-op: "Headquarters"
# is a frequent name that refers to a DIFFERENT organisation in every document,
# so it must keep going to the model. Recording the rejection stops the
# suggestion report from proposing it again at every review.
RESOLUTION_NAME_RULE_SAME_ENTITY = "same_entity"
RESOLUTION_NAME_RULE_ADJUDICATE = "adjudicate"
RESOLUTION_NAME_RULE_DECISIONS: tuple[str, ...] = (
    RESOLUTION_NAME_RULE_SAME_ENTITY,
    RESOLUTION_NAME_RULE_ADJUDICATE,
)

RESOLUTION_RUN_PENDING = "pending"
# Created by the API and waiting for the resolution worker to pick it up.
RESOLUTION_RUN_QUEUED = "queued"
RESOLUTION_RUN_RUNNING = "running"
# Operator asked a running run to stop; the worker aborts at its next
# cooperative check and flips the run to cancelled (extraction-batch pattern:
# cancellation flows through the status column the runner re-reads).
RESOLUTION_RUN_CANCELLING = "cancelling"
RESOLUTION_RUN_COMPLETED = "completed"
RESOLUTION_RUN_FAILED = "failed"
RESOLUTION_RUN_CANCELLED = "cancelled"
RESOLUTION_RUN_STATUSES: tuple[str, ...] = (
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_CANCELLED,
)
#: Not finished: a run in any of these may still write decisions and revisions.
ACTIVE_RESOLUTION_RUN_STATUSES: tuple[str, ...] = (
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    RESOLUTION_RUN_CANCELLING,
)
#: Never started: a cancel ends these at once instead of asking a worker to stop.
UNSTARTED_RESOLUTION_RUN_STATUSES: tuple[str, ...] = (
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
)
#: Finished: completed, failed or cancelled.
TERMINAL_RESOLUTION_RUN_STATUSES: tuple[str, ...] = (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_CANCELLED,
)
ENTITY_RESOLUTION_ACTIVE_ROOT_UNIQUE_INDEX = (
    "uq_entity_resolution_runs_one_active_root_per_contract"
)


def is_active_root_conflict(exc: BaseException) -> bool:
    """Whether an IntegrityError is a contract's one-active-root index firing,
    meaning a resolution run for that contract is already active."""

    diag = getattr(getattr(exc, "orig", None), "diag", None)
    return getattr(diag, "constraint_name", None) == ENTITY_RESOLUTION_ACTIVE_ROOT_UNIQUE_INDEX


RESOLUTION_CANDIDATE_AUTO_MERGE = "auto_merge"
RESOLUTION_CANDIDATE_REVIEW = "review"
RESOLUTION_CANDIDATE_CANNOT_LINK = "cannot_link"
# A directional specialization_of verdict: the pair is not the same entity, but one
# is a narrower facet of the other. Auto-applied as a relationship, never merged.
RESOLUTION_CANDIDATE_SPECIALIZATION = "specialization"
RESOLUTION_CANDIDATE_ACTIONS: tuple[str, ...] = (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
)
# A cross-project match: records of two projects are the same entity, so the
# source project links its record to the other project's. Never merged.
RESOLUTION_CANDIDATE_LINK = "link"
#: ``source_kind`` of candidates and decisions a cross-project run writes.
CROSS_PROJECT_LINK_SOURCE_KIND = "cross_project_link"
#: ``requested.job_kind`` of a run that links records into another project.
CROSS_PROJECT_RUN_JOB_KIND = "cross_project_link"

RESOLUTION_STRATEGY_DISABLED = "disabled"
RESOLUTION_STRATEGY_DETERMINISTIC_ONLY = "deterministic_only"
RESOLUTION_STRATEGY_PROBABILISTIC_AUTO = "probabilistic_auto"
RESOLUTION_STRATEGY_QA_SAMPLE = "qa_sample"
RESOLUTION_STRATEGIES: tuple[str, ...] = (
    RESOLUTION_STRATEGY_DISABLED,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    RESOLUTION_STRATEGY_QA_SAMPLE,
)

# How a contract resolves the pairs that fall to review -- M3's below-gate uncertain
# tail (and insufficient_context). ``manual`` sends them to the human review queue;
# ``llm`` escalates them to the LLM judge, whose outcome then applies.
REVIEW_MODE_MANUAL = "manual"
REVIEW_MODE_LLM = "llm"
REVIEW_MODES: tuple[str, ...] = (REVIEW_MODE_MANUAL, REVIEW_MODE_LLM)

GRAPH_REVISION_ACTIVE = "active"
GRAPH_REVISION_INACTIVE = "inactive"
GRAPH_REVISION_STATUSES: tuple[str, ...] = (GRAPH_REVISION_ACTIVE, GRAPH_REVISION_INACTIVE)


__all__ = [
    "is_active_root_conflict",
    "CROSS_PROJECT_LINK_SOURCE_KIND",
    "CROSS_PROJECT_RUN_JOB_KIND",
    "ENTITY_RESOLUTION_ACTIVE_ROOT_UNIQUE_INDEX",
    "GRAPH_REVISION_ACTIVE",
    "GRAPH_REVISION_INACTIVE",
    "GRAPH_REVISION_STATUSES",
    "IDENTIFIER_CLAIM_INVALID",
    "IDENTIFIER_CLAIM_STATUSES",
    "IDENTIFIER_CLAIM_UNVALIDATED",
    "IDENTIFIER_CLAIM_VALID",
    "RESOLUTION_CANDIDATE_ACTIONS",
    "RESOLUTION_CANDIDATE_AUTO_MERGE",
    "RESOLUTION_CANDIDATE_CANNOT_LINK",
    "RESOLUTION_CANDIDATE_LINK",
    "RESOLUTION_CANDIDATE_REVIEW",
    "RESOLUTION_CANDIDATE_SPECIALIZATION",
    "RESOLUTION_NAME_RULE_ADJUDICATE",
    "RESOLUTION_NAME_RULE_DECISIONS",
    "RESOLUTION_NAME_RULE_SAME_ENTITY",
    "RESOLUTION_RUN_CANCELLED",
    "RESOLUTION_RUN_CANCELLING",
    "RESOLUTION_RUN_COMPLETED",
    "RESOLUTION_RUN_FAILED",
    "RESOLUTION_RUN_PENDING",
    "ACTIVE_RESOLUTION_RUN_STATUSES",
    "UNSTARTED_RESOLUTION_RUN_STATUSES",
    "TERMINAL_RESOLUTION_RUN_STATUSES",
    "RESOLUTION_RUN_QUEUED",
    "RESOLUTION_RUN_RUNNING",
    "RESOLUTION_RUN_STATUSES",
    "RESOLUTION_STRATEGIES",
    "RESOLUTION_STRATEGY_DETERMINISTIC_ONLY",
    "RESOLUTION_STRATEGY_DISABLED",
    "RESOLUTION_STRATEGY_PROBABILISTIC_AUTO",
    "RESOLUTION_STRATEGY_QA_SAMPLE",
    "REVIEW_MODE_LLM",
    "REVIEW_MODE_MANUAL",
    "REVIEW_MODES",
]
