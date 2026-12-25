"""Resolution runs requested automatically when a source refresh writes entities.

A tabular materialization that writes new or changed entities of a resolvable
type asks for one resolution run of that type, on the branch it wrote to. The
request is a ``pending`` run row written in the materialization's own
transaction, so it commits with the entities it covers.

Coalescing. A run reads its candidate set after it flips ``queued`` to
``running`` and never re-reads it. So:

* An unstarted ``queued`` run (``started_at`` is NULL) still covers the new
  entities. The request takes a ``FOR SHARE`` lock on it, which makes the
  worker's queued->running flip (``FOR UPDATE``) wait until the entities
  commit, and records "coalesced". ``SKIP LOCKED``: a run whose flip holds the
  row right now is treated as started.
* A started run (``running``, ``cancelling``, or ``queued`` again after a
  worker handoff) may already have read its candidates, so entities written
  now need a follow-up. At most one ``pending`` follow-up exists per
  (project, branch, type); a request finds it (``FOR SHARE SKIP LOCKED``, so
  the follow-up cannot be promoted and start before this commit) or creates
  it.

Several tabs refreshing at once therefore leave one active run plus one
pending run per type. Two requests racing on an empty slot can each create a
pending row; promotion keeps the oldest and closes the rest as coalesced.

Promotion (``automatic_run_promotion``) turns the pending row into a
``queued`` run once no run of that type is active. It re-reads the contract at promotion, so a
contract disabled while the request waited closes the request instead of
running it.

Requests never write ``queued`` rows. A queued row falls under the
one-active-root unique index, and an insert racing another uncommitted insert
waits for that transaction, which for a materialization can be minutes.

Merge application. Automatic runs pass ``apply_auto_merge=True`` (see
``automatic_run_applies_auto_merge``).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import (
    ACTIVE_RESOLUTION_RUN_STATUSES,
)
from backend.modules.ontology.asset_contracts.types import ENTITY_RESOLUTION_CONTRACT_WILDCARD
from backend.modules.ontology.identity_resolution.contract_admin import active_contract_for_type
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.type_scope import is_world_entity_type
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
    composite_key_matches_across_sources,
    entity_unique_composite_key_specs,
)
from backend.modules.ontology.identity_resolution.types_constants import _normalize_key

logger = logging.getLogger(__name__)

#: Strategies that resolve. ``disabled`` considers nothing and ``qa_sample``
#: only samples, so neither is ever started automatically.
AUTOMATIC_STRATEGIES = frozenset(
    {RESOLUTION_STRATEGY_DETERMINISTIC_ONLY, RESOLUTION_STRATEGY_PROBABILISTIC_AUTO}
)
_TABULAR_MATERIALIZATION_TRIGGER = "tabular_materialization"

SKIP_OPERATIONAL_TYPE = "operational type"
SKIP_NO_ACTIVE_CONTRACT = "no active contract"
SKIP_NO_CHANGED_ENTITIES = "no new or changed entities"
SKIP_CONTRACT_CANNOT_RUN = "contract cannot run"

# The statuses the one-active-root index counts: every active status but pending.
_ACTIVE_ROOT_STATUSES = tuple(
    status for status in ACTIVE_RESOLUTION_RUN_STATUSES if status != RESOLUTION_RUN_PENDING
)
GRAPH_REPAIR_ENGINE = "graph_repair"

SessionFactory = Callable[[], AbstractContextManager[Session]]


@dataclass(frozen=True)
class ResolutionRequestOutcome:
    """What a materialization did about entity resolution, as a projection stage."""

    details: dict[str, Any] = field(default_factory=dict)

    @property
    def stage_status(self) -> str:
        return "skipped" if self.details.get("outcome") == "skipped" else "completed"


def automatic_run_applies_auto_merge(contract: EntityResolutionContract) -> bool:
    """Whether an automatic run applies the contract's auto-merge decisions.

    True for every strategy that runs automatically. The contract already
    decides, pair by pair, what merges: ``auto_apply_confidence`` and the
    auto-merge confidence floor set which adjudicator outcomes land in the
    auto-merge band, ``application_policy`` can widen that band, and
    ``review_mode`` routes the uncertain tail to people or the LLM judge. Its
    activation gates then withhold every merge of a run that fails them.
    ``apply_auto_merge=False`` would override all of that by turning the
    auto-merge band into proposals; on the admin API it is a per-run operator
    choice, not something the contract can express, so automatic runs never
    choose it.
    """

    if not runs_automatically(contract):
        raise ValueError(f"strategy {contract.strategy!r} never runs automatically")
    return True


def mapping_resolution_entity_type(mapping_config: dict[str, Any] | None) -> str | None:
    """The contract key of the entity type a tabular mapping writes."""

    raw = str((mapping_config or {}).get("entity_type") or "").strip()
    return _normalize_key(raw) or None


def runs_automatically(contract: EntityResolutionContract | None) -> bool:
    return contract is not None and contract.strategy in AUTOMATIC_STRATEGIES


def resolves_operational_type(contract: EntityResolutionContract) -> bool:
    """Whether the contract gives an operational type an exact cross-source rule.

    Operational types (shipments, orders, records) are never compared by
    similarity, and a rule compiled from one table only repeats that table's
    own identity, so neither is worth a run. A key that crosses sources is a
    rule somebody stated about this one type: the same record arrives from
    several sources. A wildcard contract is not such a statement.
    """

    return (
        contract.strategy == RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
        and contract.entity_type_name != ENTITY_RESOLUTION_CONTRACT_WILDCARD
        and any(
            composite_key_matches_across_sources(spec)
            for spec in entity_unique_composite_key_specs(contract)
        )
    )


def resolves_by_itself(
    session: Session,
    *,
    contract: EntityResolutionContract,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> bool:
    """Whether a changed graph may start a run of this type without a person asking."""

    return resolves_operational_type(contract) or is_world_entity_type(
        session, tenant_id=tenant_id, project_id=project_id, entity_type=entity_type_name
    )


def _skipped(entity_type_name: str | None, reason: str, **extra: Any) -> ResolutionRequestOutcome:
    details: dict[str, Any] = {"outcome": "skipped", "reason": reason, **extra}
    if entity_type_name:
        details["entity_type"] = entity_type_name
    return ResolutionRequestOutcome(details=details)


def request_resolution_after_materialization(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
    changed_entity_count: int,
    actor_id: uuid.UUID | None,
    materialization_run_id: uuid.UUID,
    mapping_id: uuid.UUID,
) -> ResolutionRequestOutcome:
    """Ask for a resolution run covering this materialization's entities.

    Runs inside the materialization transaction, under the branch scope it
    wrote to. Never commits and never waits on a long transaction.
    """

    if not entity_type_name:
        return _skipped(None, SKIP_NO_ACTIVE_CONTRACT, detail="mapping has no entity type")
    if changed_entity_count <= 0:
        return _skipped(entity_type_name, SKIP_NO_CHANGED_ENTITIES)
    # The single-row contract read first: the stratum check loads the
    # project's type graph, which a project without a contract never needs.
    contract = _governing_contract(
        session, tenant_id=tenant_id, project_id=project_id, entity_type_name=entity_type_name
    )
    if contract is not None and not resolves_by_itself(
        session,
        contract=contract,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
    ):
        return _skipped(entity_type_name, SKIP_OPERATIONAL_TYPE)
    if contract is None or not runs_automatically(contract):
        return _skipped(
            entity_type_name,
            SKIP_NO_ACTIVE_CONTRACT,
            contract_strategy=contract.strategy if contract is not None else None,
        )
    return request_automatic_run(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        contract=contract,
        actor_id=actor_id,
        trigger={
            "kind": _TABULAR_MATERIALIZATION_TRIGGER,
            "materialization_run_id": str(materialization_run_id),
            "mapping_id": str(mapping_id),
        },
        details={"entity_type": entity_type_name, "changed_entities": changed_entity_count},
    )


def request_automatic_run(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract: EntityResolutionContract,
    actor_id: uuid.UUID | None,
    trigger: dict[str, Any],
    details: dict[str, Any],
) -> ResolutionRequestOutcome:
    """Coalesce into the type's unstarted or pending run, or write a pending one."""

    # Runs are keyed by the contract's type: a wildcard contract's run is '*'
    # and covers every world type at once.
    run_type = contract.entity_type_name
    base = {
        **details,
        "contract_entity_type": run_type,
        "contract_id": str(contract.id),
        "contract_version": contract.version,
    }
    active = active_root_run(session, project_id=project_id, entity_type_name=run_type)
    if (
        active is not None
        and not (active.metadata_json or {}).get("requested", {}).get("target_project_id")
        and _hold_unstarted(session, active.id)
    ):
        return ResolutionRequestOutcome(
            details={**base, "outcome": "coalesced", "resolution_run_id": str(active.id)}
        )
    if active is not None:
        base["starts_after_run_id"] = str(active.id)
    pending = _held_pending(session, project_id=project_id, entity_type_name=run_type)
    if pending is not None:
        return ResolutionRequestOutcome(
            details={
                **base,
                "outcome": "coalesced",
                "resolution_run_id": str(pending.id),
                "run_status": RESOLUTION_RUN_PENDING,
            }
        )
    apply_auto_merge = automatic_run_applies_auto_merge(contract)
    try:
        run = create_queued_resolution_run(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            contract_id=contract.id,
            actor_id=actor_id,
            apply_auto_merge=apply_auto_merge,
            run_to_convergence=True,
            status=RESOLUTION_RUN_PENDING,
            use_contract_model_delegation=True,
            trigger=trigger,
        )
    except InvalidResolutionContractError as exc:
        return _skipped(details.get("entity_type"), SKIP_CONTRACT_CANNOT_RUN, detail=str(exc))
    return ResolutionRequestOutcome(
        details={
            **base,
            "outcome": "enqueued",
            "resolution_run_id": str(run.id),
            "run_status": RESOLUTION_RUN_PENDING,
            "apply_auto_merge": apply_auto_merge,
        }
    )


def _governing_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> EntityResolutionContract | None:
    """The type's own contract, else the project's wildcard contract.

    A type's own contract wins even when it disables resolution, so a type
    excluded on purpose is not swept back in by the wildcard.
    """

    for contract_type in (entity_type_name, ENTITY_RESOLUTION_CONTRACT_WILDCARD):
        contract = active_contract_for_type(
            session, tenant_id=tenant_id, project_id=project_id, entity_type_name=contract_type
        )
        if contract is not None:
            return contract
    return None


def root_run_clauses() -> tuple[Any, ...]:
    """What makes a run one that holds its type's slot.

    Graph-repair jobs and the convergence passes of a cycle never do.
    """

    return (
        col(EntityResolutionRun.engine) != GRAPH_REPAIR_ENGINE,
        func.jsonb_extract_path_text(
            EntityResolutionRun.metadata_json, "resolution_cycle", "cycle_run_id"
        ).is_(None),
    )


def active_root_run(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> EntityResolutionRun | None:
    """The type's queued/running run, as counted by the one-active-root index."""

    return session.exec(
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.project_id) == project_id)
        .where(col(EntityResolutionRun.entity_type_name) == entity_type_name)
        .where(col(EntityResolutionRun.status).in_(_ACTIVE_ROOT_STATUSES))
        .where(*root_run_clauses())
        .order_by(col(EntityResolutionRun.created_at))
        .limit(1)
    ).first()


def _hold_unstarted(session: Session, run_id: uuid.UUID) -> bool:
    """Share-lock a queued run that has not started, so it starts after this commit."""

    held = session.exec(
        select(col(EntityResolutionRun.id))
        .where(col(EntityResolutionRun.id) == run_id)
        .where(col(EntityResolutionRun.status) == RESOLUTION_RUN_QUEUED)
        .where(col(EntityResolutionRun.started_at).is_(None))
        .with_for_update(read=True, skip_locked=True)
    ).first()
    return held is not None


def pending_runs_query(*, project_id: uuid.UUID, entity_type_name: str) -> Any:
    return (
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.project_id) == project_id)
        .where(col(EntityResolutionRun.entity_type_name) == entity_type_name)
        .where(col(EntityResolutionRun.status) == RESOLUTION_RUN_PENDING)
        .order_by(col(EntityResolutionRun.created_at), col(EntityResolutionRun.id))
    )


def _held_pending(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> EntityResolutionRun | None:
    """Share-lock the type's pending run, so promotion waits for this commit."""

    return session.exec(
        pending_runs_query(project_id=project_id, entity_type_name=entity_type_name)
        .limit(1)
        .with_for_update(read=True, skip_locked=True)
    ).first()


__all__ = [
    "AUTOMATIC_STRATEGIES",
    "GRAPH_REPAIR_ENGINE",
    "SKIP_CONTRACT_CANNOT_RUN",
    "SKIP_NO_ACTIVE_CONTRACT",
    "SKIP_NO_CHANGED_ENTITIES",
    "SKIP_OPERATIONAL_TYPE",
    "ResolutionRequestOutcome",
    "active_root_run",
    "automatic_run_applies_auto_merge",
    "mapping_resolution_entity_type",
    "pending_runs_query",
    "request_automatic_run",
    "resolves_operational_type",
    "root_run_clauses",
    "request_resolution_after_materialization",
    "runs_automatically",
]
