"""Pydantic request/response models for the operational ontology action API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from backend.modules.managed_pipelines.run_file_deliverables import RunFileDeliverable
from backend.modules.ontology.operations import EditableSurface
from backend.modules.ontology.operations.effect_shapes import VALUE_BINDING_GUIDANCE

EFFECT_SCHEMA_DESCRIPTION = (
    "Graph writes: {} for none, or {'version': 1, 'effects': ["
    "{'kind': 'update_target_properties', 'properties': {'priority': 'high', "
    "'note': {'parameter': 'note'}, 'closed_by': {'run': 'executed_by'}, "
    "'closed_at': {'run': 'executed_at'}, 'closed_by_name': {'run': 'executed_by_name'}}}, "
    "{'kind': 'create_relationship', 'relationship_type': 'case_part', "
    "'from_ref': 'target', 'to_ref': 'param:part_entity_id'}]}. "
    "Run bindings: id, proposed_by, approved_by, executed_by (user ids), proposed_at, "
    "approved_at, executed_at (ISO times), and proposed_by_name, approved_by_name, "
    "executed_by_name (the person's display name); each is null when the run has no such fact. "
    "create_entity can set state to a declared operational state, and upsert_related_entities "
    "takes state (one state for every item) or state_item_field (each item's own). "
    "Entity refs: target, entity:<id>, param:<parameter>, created:<ref>, linked:<relationship>, "
    "target_property_entity:<property>. update_entity, update_entity_state and the relationship "
    "effects also accept linked_all:<relationship> or param_all:<array parameter> (up to 1000 "
    "records, one side of a link) with optional exclude_refs, e.g. "
    "{'kind': 'create_relationship', 'relationship_type': 'escalation_holds', "
    "'from_ref': 'target', 'to_ref': 'param_all:job_ids'}. "
    "upsert_related_entities property bindings use {'item_field': 'name'} for each array item, "
    "and may also bind {'run': <field>} or {'now': true}; "
    "use direction 'related_to_target' or 'target_to_related'. "
    "Add item_links to link each item to other existing records it names, e.g. "
    "{'relationship_type': 'reserves_part', 'entity_type': 'part', 'item_field': 'part_number', "
    "'match': 'property', 'match_property': 'part_number'} or match 'id' for an entity id. "
    + VALUE_BINDING_GUIDANCE
    + "Use real declared property, parameter, and relationship names. "
    "Unknown keys and unsupported effect kinds are rejected."
)


_TARGET_ENTITY_TYPE_DESCRIPTION = (
    "The type the action runs on: an operational type, whose records move through "
    "declared states, or a world type (a part, a vendor, a person), whose records have "
    "none. An action on a world type takes no allowed_source_states or resulting_state "
    "and never moves the target's own state; its effects can still update the record, "
    "link it, and move the state of a linked operational record."
)


class OperationApprovalPolicy(BaseModel):
    """Typed public fields for governed operation policy.

    Unknown fields remain round-trippable so tenant extensions do not break,
    while generated clients discover the policy keys enforced by Lodge.
    """

    requires_approval: Optional[bool] = None
    allow_auto_execute: Optional[bool] = None
    required_role: Optional[Literal["viewer", "editor", "admin"]] = None
    blocked_target_properties: Optional[list[str]] = None
    required_target_properties: Optional[list[str]] = None
    review_decisions: Optional[list[Literal["approve", "reject", "request_revision"]]] = None
    revision_state: Optional[str] = Field(default=None, min_length=1, max_length=64)
    allow_parallel_runs: Optional[bool] = None
    approver_roles: Optional[list[str]] = Field(
        default=None,
        description=(
            "Role ids or role keys allowed to approve, reject, or request revision "
            "of this operation's runs, in addition to operation.run.approve."
        ),
    )
    allow_self_approval: Optional[bool] = Field(
        default=None,
        description=(
            "False stops the user who proposed a run, and for agent output the user "
            "who launched the agent, from approving it. Default true."
        ),
    )
    review_agent_output: Optional[bool] = Field(
        default=None,
        description=(
            "agent_task operations only. True holds the values the agent reports in "
            "pending_output_review until a reviewer approves them; nothing is written "
            "before that. Default false."
        ),
    )

    model_config = {"extra": "allow"}


class OperationTypeCreate(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = None
    target_entity_type: str = Field(
        min_length=1, max_length=64, description=_TARGET_ENTITY_TYPE_DESCRIPTION
    )
    parameter_schema: dict[str, Any] = Field(default_factory=dict)
    allowed_source_states: list[str] = Field(default_factory=list)
    resulting_state: Optional[str] = Field(default=None, max_length=64)
    approval_policy: OperationApprovalPolicy = Field(default_factory=OperationApprovalPolicy)
    side_effect_kind: str = Field(default="none", max_length=64)
    execution_adapter: str = Field(default="noop", max_length=64)
    adapter_config: dict[str, Any] = Field(default_factory=dict)
    effect_schema: dict[str, Any] = Field(
        default_factory=dict, description=EFFECT_SCHEMA_DESCRIPTION
    )


class OperationTypeUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    description: Optional[str] = None
    target_entity_type: Optional[str] = Field(
        default=None, min_length=1, max_length=64, description=_TARGET_ENTITY_TYPE_DESCRIPTION
    )
    parameter_schema: Optional[dict[str, Any]] = None
    allowed_source_states: Optional[list[str]] = None
    resulting_state: Optional[str] = Field(default=None, max_length=64)
    approval_policy: Optional[OperationApprovalPolicy] = None
    side_effect_kind: Optional[str] = Field(default=None, max_length=64)
    execution_adapter: Optional[str] = Field(default=None, max_length=64)
    adapter_config: Optional[dict[str, Any]] = None
    effect_schema: Optional[dict[str, Any]] = Field(
        default=None, description=EFFECT_SCHEMA_DESCRIPTION
    )


class OperationRunCreate(BaseModel):
    connector_id: uuid.UUID | None = None
    operation_type_id: uuid.UUID
    target_entity_id: uuid.UUID
    parameters: dict[str, Any] = Field(default_factory=dict)
    source_refs: list[dict[str, Any]] = Field(default_factory=list)
    proposed_by_kind: str = Field(default="user", max_length=32)
    execute: bool = Field(
        default=False,
        description=(
            "Execute the run in the same request when its policy approves it "
            "on creation. Needs operation.run.execute, like the execute route; "
            "a run that needs approval is returned pending as usual."
        ),
    )


class OperationRunParametersUpdate(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)


class OperationRunTargetPropertiesUpdate(BaseModel):
    properties: dict[str, Any] = Field(default_factory=dict)


class OperationRunApprove(BaseModel):
    expected_version: Optional[str] = Field(
        default=None,
        max_length=64,
        description=(
            "The run's review_version when the reviewer read it. Required to approve "
            "an agent's output held in pending_output_review; checked when given for "
            "a proposal. A mismatch is a 409: the run changed after it was reviewed."
        ),
    )


class OperationRunBulkReviewRequest(BaseModel):
    project_id: uuid.UUID
    run_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["approve_execute", "cancel"]
    expected_versions: dict[uuid.UUID, str] = Field(
        default_factory=dict,
        description=(
            "review_version per run id, as the reviewer read it. Required for each "
            "run holding an agent's output when the action approves."
        ),
    )


class OperationTypeRead(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    display_name: str
    description: Optional[str]
    target_entity_type: str
    parameter_schema: dict[str, Any]
    allowed_source_states: list[str]
    resulting_state: Optional[str]
    approval_policy: dict[str, Any]
    side_effect_kind: str
    execution_adapter: str
    adapter_config: dict[str, Any]
    effect_schema: dict[str, Any]
    status: str
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class OperationTypeRevisionRead(BaseModel):
    """One recorded version of an operation type's policy-relevant definition."""

    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID]
    operation_type_id: uuid.UUID
    revision: int
    definition: dict[str, Any]
    definition_sha256: str
    created_by: Optional[uuid.UUID]
    created_at: datetime

    model_config = {"from_attributes": True}


class OperationRunRead(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    tenant_id: Optional[uuid.UUID] = None
    operation_type_id: uuid.UUID
    # The operation type revision the run was proposed under and the one it
    # executed under, and the digest of the function source a function-backed
    # run executed. Null on runs that predate revision recording.
    operation_type_revision_id: Optional[uuid.UUID] = None
    executed_operation_type_revision_id: Optional[uuid.UUID] = None
    function_source_sha256: Optional[str] = None
    target_entity_id: uuid.UUID
    target_entity_ids: list[str]
    status: str
    parameters: dict[str, Any]
    policy_decision: dict[str, Any]
    result: dict[str, Any]
    result_withheld: bool = False
    error: Optional[str]
    source_refs: list[dict[str, Any]]
    source_refs_withheld: bool = False
    proposed_by: Optional[uuid.UUID]
    proposed_by_kind: str
    approved_by: Optional[uuid.UUID]
    approved_at: Optional[datetime]
    executed_by: Optional[uuid.UUID]
    executed_at: Optional[datetime]
    # Who approved or rejected the agent's reported output, for an operation
    # that holds it for review. Separate from the decision to run at all.
    output_reviewed_by: Optional[uuid.UUID] = None
    output_reviewed_at: Optional[datetime] = None
    cancel_requested_at: Optional[datetime]
    managed_pipeline_run_id: Optional[uuid.UUID]
    managed_pipeline_run_node_id: Optional[uuid.UUID]
    project_branch_id: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    # Display + review context populated by _run_reads_with_context so the
    # review surfaces can name, label, and (for pending runs) edit the run
    # without a second round-trip.
    operation_name: Optional[str] = None
    operation_display_name: Optional[str] = None
    execution_adapter: Optional[str] = None
    target_entity_name: Optional[str] = None
    proposed_by_display_name: Optional[str] = None
    approved_by_display_name: Optional[str] = None
    executed_by_display_name: Optional[str] = None
    output_reviewed_by_display_name: Optional[str] = None
    # Opaque version of the parameters as this caller read them, for approve's
    # expected_version. Null when the caller cannot see the values.
    review_version: Optional[str] = None
    # True when parameter values are withheld from this caller (the target or
    # its properties are not visible to them); the values read "[redacted]".
    parameters_withheld: bool = False
    policy_decision_withheld: bool = False
    # Operation-type declarations the shared review card reads: the parameter
    # and effect schemas (for labels/summaries), the reviewer decisions the
    # operation allows, and the derived editable field surface (prefilled).
    parameter_schema: dict[str, Any] = Field(default_factory=dict)
    effect_schema: dict[str, Any] = Field(default_factory=dict)
    review_decisions: list[str] = Field(default_factory=list)
    # Whether the caller may approve this pending run now: operation.run.approve
    # plus the type's approver_roles and allow_self_approval. Null when the
    # route did not evaluate it.
    can_approve: Optional[bool] = None
    editable_fields: Optional[EditableSurface] = None
    # File deliverables the proposing pipeline run produced (e.g. the drafted
    # support DOCX), so a reviewer can read exactly what they are approving
    # without leaving the review card. Attached for pending-approval runs.
    run_deliverables: list[RunFileDeliverable] = Field(default_factory=list)
    progress_status: Optional[str] = None
    progress_stage: Optional[str] = None
    progress_detail: Optional[str] = None
    progress_detail_withheld: bool = False
    progress_stages_completed: int = 0

    model_config = {"from_attributes": True}


class OperationRunWithdrawn(BaseModel):
    """What a proposer who cannot read the run queue learns from withdrawing their run."""

    id: uuid.UUID
    status: str


class OperationRunBulkReviewResult(BaseModel):
    run_id: uuid.UUID
    ok: bool
    status: Optional[str] = None
    error: Optional[str] = None
    run: Optional[OperationRunRead] = None


class OperationRunBulkReviewRead(BaseModel):
    action: Literal["approve_execute", "cancel"]
    total: int
    succeeded: int
    failed: int
    results: list[OperationRunBulkReviewResult]


class OperationEventRead(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    operation_run_id: uuid.UUID
    kind: str
    actor_user_id: Optional[uuid.UUID]
    # The actor's display name, when they are in the run's tenant, a platform
    # account, or an owner or member of the run's project. A caller allowed to
    # approve runs sees the actor's email instead when they have no name.
    actor_display_name: Optional[str] = None
    payload: dict[str, Any]
    payload_withheld: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PendingApprovalCount(BaseModel):
    """Count of live runs waiting on a reviewer (pending_approval and
    pending_output_review) for the Approvals-tab badge."""

    count: int
