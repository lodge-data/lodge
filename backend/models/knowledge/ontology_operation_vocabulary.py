"""The statuses, event kinds and adapters an operation type, run or event may hold.

Re-exported by :mod:`backend.models.knowledge.ontology_operations`, whose check
constraints are built from them.
"""

OPERATION_TYPE_STATUSES = ("active", "archived")
OPERATION_RUN_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "executing",
    # An agent_task run whose type sets ``approval_policy.review_agent_output``:
    # the agent reported, its effects are held, and a reviewer decides them.
    "pending_output_review",
    "succeeded",
    "failed",
    "cancelled",
)
#: The statuses a reviewer decides: a proposal waiting to run, or an agent's
#: reported output waiting to be applied.
REVIEW_PENDING_RUN_STATUSES = ("pending_approval", "pending_output_review")
#: Non-terminal statuses: a run in one of these is outstanding work on its
#: target and blocks a duplicate open run of the same operation.
OPEN_RUN_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "executing",
    "pending_output_review",
)
OPERATION_EVENT_KINDS = (
    "created",
    "validated",
    "approval_requested",
    "approved",
    "cancelled",
    "executing",
    "succeeded",
    "failed",
    "rollback",
    "correction",
    # Reviewer edited a pending run's parameters or the target's properties
    # before deciding, and requested a revision (state move + terminate).
    "edited",
    "revision_requested",
)

#: How an operation actually does its work.
#:
#: ``function`` and ``agent_task`` are the same two capabilities
#: pipelines already have, reachable from the operational lifecycle at a
#: different granularity: a pipeline node runs over rows and produces data, an
#: adapter runs over one object and produces an operation effect.
WORKER_BACKED_OPERATION_ADAPTERS = (
    "connector_write",
    "agent_task",
    "model_inference",
    "media_comparison",
    "observation_identity_correction",
    "resource_task",
    "route_planning",
)

OPERATION_ADAPTERS = (
    "noop",
    "notification",
    "webhook",
    "email",
    "function",
    *WORKER_BACKED_OPERATION_ADAPTERS,
)

#: Longest ``Idempotency-Key`` an operation run creation accepts and stores.
IDEMPOTENCY_KEY_MAX_LENGTH = 200
