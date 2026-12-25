"""Policy resolution and dispatch helpers for ontology projection triggers."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.asset_graph.core.downstream_policy import (
    DOWNSTREAM_POLICY_DISABLED,
    DOWNSTREAM_POLICY_EXPLICIT_CHECKPOINT,
    DOWNSTREAM_POLICY_IMMEDIATE,
    DOWNSTREAM_POLICY_KEY,
    DOWNSTREAM_POLICY_MANUAL,
    DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
    DOWNSTREAM_POLICY_TERMINAL_ONLY,
)
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.sensors import SensorDispatchRequest
from backend.modules.assets import AssetKind

PROJECTION_TRIGGER_EVENT = "event"
PROJECTION_TRIGGER_MANUAL = "manual"
PROJECTION_TRIGGER_PIPELINE = "pipeline"
PROJECTION_TRIGGER_SCHEDULED = "scheduled"

PROJECTION_POLICY_DISABLED = DOWNSTREAM_POLICY_DISABLED
PROJECTION_POLICY_IMMEDIATE = DOWNSTREAM_POLICY_IMMEDIATE
PROJECTION_POLICY_MANUAL = DOWNSTREAM_POLICY_MANUAL
PROJECTION_POLICY_TERMINAL_ONLY = DOWNSTREAM_POLICY_TERMINAL_ONLY
PROJECTION_POLICY_EXPLICIT_CHECKPOINT = DOWNSTREAM_POLICY_EXPLICIT_CHECKPOINT
PROJECTION_POLICY_MODES = frozenset(
    {
        PROJECTION_POLICY_DISABLED,
        PROJECTION_POLICY_IMMEDIATE,
        PROJECTION_POLICY_MANUAL,
        PROJECTION_POLICY_TERMINAL_ONLY,
        PROJECTION_POLICY_EXPLICIT_CHECKPOINT,
    }
)

PROJECTION_STAGE_ENTITY = "entity_projection"
PROJECTION_STAGE_ENTITY_RESOLUTION = "entity_resolution"
PROJECTION_STAGE_PROFILE = "profile_consolidation"
PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS = "deterministic_relationship_projection"
PROJECTION_STAGE_INFERRED_RELATIONSHIPS = "inferred_relationship_projection"
PROJECTION_STAGE_REVIEW = "review_decisions"
PROJECTION_STAGE_GRAPH_WRITES = "graph_writes"
PROJECTION_STAGE_STALE_CLEANUP = "stale_cleanup"

DEFAULT_PROJECTION_STAGE_ORDER = (
    PROJECTION_STAGE_ENTITY,
    PROJECTION_STAGE_ENTITY_RESOLUTION,
    PROJECTION_STAGE_PROFILE,
    PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS,
    PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
    PROJECTION_STAGE_REVIEW,
    PROJECTION_STAGE_GRAPH_WRITES,
    PROJECTION_STAGE_STALE_CLEANUP,
)
PROJECTION_STAGE_ORDER_SET = frozenset(DEFAULT_PROJECTION_STAGE_ORDER)

CONTEXT_TRIGGER_KIND = "ontology_projection_trigger_kind"
CONTEXT_POLICY_ID = "ontology_projection_policy_id"
CONTEXT_POLICY_MODE = "ontology_projection_policy_mode"
CONTEXT_POLICY_STAGE_ORDER = "ontology_projection_stage_order"
CONTEXT_ONTOLOGY_CONTRACT_MODE = "ontology_contract_mode"
CONTEXT_ONTOLOGY_CONTRACT_STATUS = "ontology_contract_status"

_TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY = "tabular_entity_projection_mode"
_TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS = "agent_rows"


@dataclass(frozen=True)
class ResolvedOntologyProjectionPolicy:
    """Effective projection policy for one source asset checkpoint."""

    policy_id: str
    mode: str
    target_asset_key: str
    stage_order: tuple[str, ...]
    checkpoint_asset_keys: tuple[str, ...] = ()
    row_id: uuid.UUID | None = None
    # Keep the row fetched during resolution so contract compilation and
    # dispatch construction do not immediately issue the same SELECT again.
    policy_row: OntologyProjectionPolicy | None = None
    # Distinguish resolver output from policy metadata reconstructed by an
    # asset execution. The latter must still consult the current policy row.
    resolved_by_policy_lookup: bool = False

    @property
    def dispatches_on_event(self) -> bool:
        return self.mode == PROJECTION_POLICY_IMMEDIATE


def normalize_projection_policy_mode(raw: object | None) -> str:
    """Normalize legacy downstream policy values into projection modes."""

    if raw is None:
        return PROJECTION_POLICY_IMMEDIATE
    value = str(raw).strip().lower()
    if value == DOWNSTREAM_POLICY_PIPELINE_DEFERRED:
        return PROJECTION_POLICY_TERMINAL_ONLY
    if value in PROJECTION_POLICY_MODES:
        return value
    return PROJECTION_POLICY_MANUAL


def normalize_projection_stage_order(raw: object) -> tuple[str, ...]:
    """Return a safe projection stage order with every required stage present."""

    if not isinstance(raw, list) or not raw:
        return DEFAULT_PROJECTION_STAGE_ORDER
    normalized: list[str] = []
    for item in raw:
        stage = str(item).strip()
        if stage in PROJECTION_STAGE_ORDER_SET and stage not in normalized:
            normalized.append(stage)
    if len(normalized) != len(DEFAULT_PROJECTION_STAGE_ORDER):
        return DEFAULT_PROJECTION_STAGE_ORDER
    return tuple(normalized)


def default_projection_stage_statuses(
    stage_order: tuple[str, ...] = DEFAULT_PROJECTION_STAGE_ORDER,
) -> dict[str, dict[str, Any]]:
    """Initial stage map for a projection run managed by the policy runner."""

    statuses: dict[str, dict[str, Any]] = {}
    for index, stage in enumerate(stage_order):
        statuses[stage] = {"status": "running" if index == 0 else "pending"}
    return statuses


def resolve_projection_policy(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    source_asset_kind: AssetKind,
    source_asset_id: uuid.UUID,
    target_asset_key: str = "tabular_ontology",
    fallback_mode: object | None = None,
) -> ResolvedOntologyProjectionPolicy:
    """Return the policy row that applies to this source, or a legacy fallback."""

    stmt = (
        select(OntologyProjectionPolicy)
        .where(col(OntologyProjectionPolicy.target_asset_key) == target_asset_key)
        .order_by(
            col(OntologyProjectionPolicy.source_asset_id).is_(None),
            col(OntologyProjectionPolicy.source_asset_kind).is_(None),
            col(OntologyProjectionPolicy.project_id).is_(None),
            col(OntologyProjectionPolicy.updated_at).desc(),
            col(OntologyProjectionPolicy.id).desc(),
        )
    )
    if tenant_id is None:
        stmt = stmt.where(col(OntologyProjectionPolicy.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyProjectionPolicy.tenant_id) == tenant_id)
    source_kind_value = source_asset_kind.value
    stmt = stmt.where(
        or_(
            col(OntologyProjectionPolicy.source_asset_kind).is_(None),
            col(OntologyProjectionPolicy.source_asset_kind) == source_kind_value,
        )
    )
    stmt = stmt.where(
        or_(
            col(OntologyProjectionPolicy.source_asset_id).is_(None),
            col(OntologyProjectionPolicy.source_asset_id) == source_asset_id,
        )
    )
    if project_id is None:
        stmt = stmt.where(col(OntologyProjectionPolicy.project_id).is_(None))
    else:
        stmt = stmt.where(
            or_(
                col(OntologyProjectionPolicy.project_id).is_(None),
                col(OntologyProjectionPolicy.project_id) == project_id,
            )
        )

    row = session.scalars(stmt).first()
    if row is None:
        mode = normalize_projection_policy_mode(fallback_mode)
        return ResolvedOntologyProjectionPolicy(
            policy_id=f"legacy:{mode}",
            mode=mode,
            target_asset_key=target_asset_key,
            stage_order=DEFAULT_PROJECTION_STAGE_ORDER,
            resolved_by_policy_lookup=True,
        )
    mode = (
        PROJECTION_POLICY_DISABLED
        if not row.enabled
        else normalize_projection_policy_mode(row.mode)
    )
    stage_order = normalize_projection_stage_order(row.stage_order)
    return ResolvedOntologyProjectionPolicy(
        policy_id=str(row.id),
        mode=mode,
        target_asset_key=row.target_asset_key,
        stage_order=stage_order,
        checkpoint_asset_keys=tuple(str(item) for item in row.checkpoint_asset_keys or ()),
        row_id=row.id,
        policy_row=row,
        resolved_by_policy_lookup=True,
    )


def resolve_projection_policy_for_event(
    session: Session,
    event: DomainEvent,
    *,
    target_asset_key: str = "tabular_ontology",
) -> ResolvedOntologyProjectionPolicy:
    """Resolve the effective ontology projection policy for a materialization event."""

    if event.asset_id is None:
        return ResolvedOntologyProjectionPolicy(
            policy_id="event:missing-asset",
            mode=PROJECTION_POLICY_DISABLED,
            target_asset_key=target_asset_key,
            stage_order=DEFAULT_PROJECTION_STAGE_ORDER,
            resolved_by_policy_lookup=True,
        )
    try:
        source_kind = AssetKind(event.asset_kind or AssetKind.DATATABLE.value)
    except ValueError:
        source_kind = AssetKind.DATATABLE
    # The project is the tenant authority for policy rows. Events stamped from
    # pre-tenancy source rows carry tenant_id NULL, which would hide every
    # tenanted policy behind the strict tenant filter in resolve_projection_policy.
    from backend.models.projects.projects import get_project_tenant_id

    tenant_id = (
        get_project_tenant_id(session, event.project_id)
        if event.project_id is not None
        else event.tenant_id
    )
    return resolve_projection_policy(
        session,
        tenant_id=tenant_id,
        project_id=event.project_id,
        source_asset_kind=source_kind,
        source_asset_id=event.asset_id,
        target_asset_key=target_asset_key,
        fallback_mode=(event.payload or {}).get(DOWNSTREAM_POLICY_KEY),
    )


def projection_requests_for_datatable_event(
    session: Session,
    event: DomainEvent,
    *,
    target_asset_key: str = "tabular_ontology",
    allow_terminal_only: bool = False,
    policy: ResolvedOntologyProjectionPolicy | None = None,
) -> tuple[SensorDispatchRequest, ...]:
    """Return tabular ontology projection dispatch requests for a DataTable event."""

    if event.asset_id is None:
        return ()
    policy = policy or resolve_projection_policy_for_event(
        session, event, target_asset_key=target_asset_key
    )
    if not policy.dispatches_on_event and not (
        allow_terminal_only and policy.mode == PROJECTION_POLICY_TERMINAL_ONLY
    ):
        return ()

    requests: list[SensorDispatchRequest] = []
    if _policy_enables_tabular_agent_rows(session, policy):
        from backend.modules.asset_graph.assets.tabular_agent_entities import (
            TABULAR_AGENT_ENTITIES_PARTITION_SPEC,
        )

        add_partition_key(session, TABULAR_AGENT_ENTITIES_PARTITION_SPEC, str(event.asset_id))
        requests.append(
            SensorDispatchRequest(
                asset_key="tabular_agent_entities",
                partition_key=str(event.asset_id),
                include_upstream=False,
                metadata={
                    CONTEXT_TRIGGER_KIND: PROJECTION_TRIGGER_EVENT,
                    CONTEXT_POLICY_ID: policy.policy_id,
                    CONTEXT_POLICY_MODE: policy.mode,
                    CONTEXT_POLICY_STAGE_ORDER: list(policy.stage_order),
                },
            )
        )
    for mapping in _active_mappings_for_datatable(session, event):
        from backend.modules.asset_graph.assets.tabular_ontology import (
            TABULAR_ONTOLOGY_PARTITION_SPEC,
        )

        add_partition_key(session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
        requests.append(
            SensorDispatchRequest(
                asset_key=target_asset_key,
                partition_key=str(mapping.id),
                include_upstream=False,
                metadata={
                    CONTEXT_TRIGGER_KIND: PROJECTION_TRIGGER_EVENT,
                    CONTEXT_POLICY_ID: policy.policy_id,
                    CONTEXT_POLICY_MODE: policy.mode,
                    CONTEXT_POLICY_STAGE_ORDER: list(policy.stage_order),
                },
            )
        )
    return tuple(requests)


def projection_request_for_document_entities_event(
    session: Session,
    event: DomainEvent,
    *,
    target_asset_key: str = "entities",
    allow_terminal_only: bool = False,
    policy: ResolvedOntologyProjectionPolicy | None = None,
) -> SensorDispatchRequest | None:
    """Return a document entity projection dispatch request for a chunk event."""

    if event.asset_id is None:
        return None
    policy = policy or resolve_projection_policy_for_event(
        session, event, target_asset_key=target_asset_key
    )
    if not policy.dispatches_on_event and not (
        allow_terminal_only and policy.mode == PROJECTION_POLICY_TERMINAL_ONLY
    ):
        return None
    return SensorDispatchRequest(
        asset_key=target_asset_key,
        partition_key=str(event.asset_id),
        include_upstream=False,
        metadata={
            CONTEXT_TRIGGER_KIND: PROJECTION_TRIGGER_EVENT,
            CONTEXT_POLICY_ID: policy.policy_id,
            CONTEXT_POLICY_MODE: policy.mode,
            CONTEXT_POLICY_STAGE_ORDER: list(policy.stage_order),
        },
    )


def _policy_enables_tabular_agent_rows(
    session: Session,
    policy: ResolvedOntologyProjectionPolicy,
) -> bool:
    row = policy.policy_row
    if row is None and policy.row_id is not None:
        # Preserve compatibility for callers that construct a policy from an
        # ID while resolved policies reuse the row they already fetched.
        row = session.get(OntologyProjectionPolicy, policy.row_id)
    if row is None or not row.enabled:
        return False
    metadata = row.metadata_json or {}
    return (
        str(metadata.get(_TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY) or "")
        == _TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
    )


def _active_mappings_for_datatable(
    session: Session,
    event: DomainEvent,
) -> tuple[TabularOntologyMapping, ...]:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.datatable_id) == event.asset_id)
        .where(col(TabularOntologyMapping.status) == "active")
        .order_by(col(TabularOntologyMapping.id).asc())
    )
    if event.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == event.tenant_id)
    return tuple(session.scalars(stmt).all())


__all__ = [
    "CONTEXT_ONTOLOGY_CONTRACT_MODE",
    "CONTEXT_ONTOLOGY_CONTRACT_STATUS",
    "CONTEXT_POLICY_ID",
    "CONTEXT_POLICY_MODE",
    "CONTEXT_POLICY_STAGE_ORDER",
    "CONTEXT_TRIGGER_KIND",
    "DEFAULT_PROJECTION_STAGE_ORDER",
    "PROJECTION_POLICY_DISABLED",
    "PROJECTION_POLICY_EXPLICIT_CHECKPOINT",
    "PROJECTION_POLICY_IMMEDIATE",
    "PROJECTION_POLICY_MANUAL",
    "PROJECTION_POLICY_MODES",
    "PROJECTION_POLICY_TERMINAL_ONLY",
    "PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS",
    "PROJECTION_STAGE_ENTITY",
    "PROJECTION_STAGE_ENTITY_RESOLUTION",
    "PROJECTION_STAGE_GRAPH_WRITES",
    "PROJECTION_STAGE_INFERRED_RELATIONSHIPS",
    "PROJECTION_STAGE_PROFILE",
    "PROJECTION_STAGE_REVIEW",
    "PROJECTION_STAGE_STALE_CLEANUP",
    "PROJECTION_TRIGGER_EVENT",
    "PROJECTION_TRIGGER_MANUAL",
    "PROJECTION_TRIGGER_PIPELINE",
    "PROJECTION_TRIGGER_SCHEDULED",
    "ResolvedOntologyProjectionPolicy",
    "default_projection_stage_statuses",
    "normalize_projection_policy_mode",
    "normalize_projection_stage_order",
    "projection_request_for_document_entities_event",
    "projection_requests_for_datatable_event",
    "resolve_projection_policy",
    "resolve_projection_policy_for_event",
]
