"""Resolution runs requested because the records entities link to changed.

A ``related_entity`` key matches two entities that link to the same record.
What it matches can change without either entity changing: a refresh links a
row to a different record, or the records two rows link to are themselves
merged. A refresh requests a run only for entities it wrote, so neither would
ever be resolved.

Both are read from the graph rather than signalled by the writer. When the
materialization worker finishes a refresh, and when a resolution run ends,
every contract of the project with such a key is asked which groups its key
would merge now. Groups waiting to be merged request one run. A link changed
any other way (by hand, or by a recovered refresh) is found the next time
either happens.

The request records the set of groups it was made for, and an unchanged set
does not request another once a run answered for it: a pair the run declined to
merge (conflicting identifiers, a person's decision, a failed activation gate)
stays declined until the set changes.
"""

from __future__ import annotations

import hashlib
import json
import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_FAILED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_groups import (
    composite_key_groups,
)
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    request_automatic_run,
    resolves_by_itself,
    root_run_clauses,
    runs_automatically,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import REQUESTED_METADATA_KEY
from backend.modules.ontology.identity_resolution.types import related_entity_key_specs

LINKED_RECORDS_TRIGGER = "linked_records"
_DIGEST_KEY = "waiting_groups_digest"
_MAX_FAILED_REQUESTS = 3


def request_linked_record_runs(
    session: Session, *, tenant_id: uuid.UUID | None, project_id: uuid.UUID
) -> list[str]:
    """Request a run for each contract whose linked-record key has groups waiting.

    Runs under the ambient branch scope. Commits after each contract, so a
    request never holds its locks while another contract's groups are read.
    Returns the contract types with a request to promote.
    """

    requested: list[str] = []
    for contract in _linked_record_contracts(session, tenant_id=tenant_id, project_id=project_id):
        entity_type_name = contract.entity_type_name
        waiting, digest = _waiting_groups(
            session, contract=contract, tenant_id=tenant_id, project_id=project_id
        )
        if not waiting or _already_requested(
            session,
            project_id=project_id,
            entity_type_name=entity_type_name,
            digest=digest,
        ):
            continue
        outcome = request_automatic_run(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            contract=contract,
            actor_id=contract.updated_by or contract.created_by,
            trigger={
                "kind": LINKED_RECORDS_TRIGGER,
                "waiting_groups": waiting,
                _DIGEST_KEY: digest,
            },
            details={"entity_type": entity_type_name},
        )
        session.commit()
        if outcome.details.get("outcome") != "skipped":
            requested.append(entity_type_name)
    return requested


def _linked_record_contracts(
    session: Session, *, tenant_id: uuid.UUID | None, project_id: uuid.UUID
) -> list[EntityResolutionContract]:
    """The project's contracts in force that run by themselves and compare links."""

    in_force: dict[str, EntityResolutionContract] = {}
    for contract in session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.tenant_id).is_not_distinct_from(tenant_id))
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(
            col(EntityResolutionContract.entity_type_name),
            col(EntityResolutionContract.version).desc(),
        )
    ):
        in_force.setdefault(contract.entity_type_name, contract)
    return [
        contract
        for contract in in_force.values()
        if runs_automatically(contract)
        and related_entity_key_specs(contract)
        and resolves_by_itself(
            session,
            contract=contract,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=contract.entity_type_name,
        )
    ]


def _waiting_groups(
    session: Session,
    *,
    contract: EntityResolutionContract,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> tuple[int, str]:
    """How many groups the contract's linked-record keys would merge, and which."""

    groups = sorted(
        [str(spec["name"]), group.values, [str(entity_id) for entity_id in group.entity_ids]]
        for spec in related_entity_key_specs(contract)
        for group in composite_key_groups(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=contract.entity_type_name,
            spec=spec,
            compare_payloads=False,
        )
    )
    return len(groups), hashlib.sha256(json.dumps(groups).encode()).hexdigest()


def _already_requested(
    session: Session, *, project_id: uuid.UUID, entity_type_name: str, digest: str
) -> bool:
    """Whether these groups were asked about and need no further run.

    A run that finished, or that somebody cancelled, answered for them. One that
    failed answered nothing, so it is asked again, until ``_MAX_FAILED_REQUESTS``
    runs in a row failed on the same groups.
    """

    recorded = col(EntityResolutionRun.metadata_json)[
        (REQUESTED_METADATA_KEY, "trigger", _DIGEST_KEY)
    ].astext
    latest = session.exec(
        select(recorded, col(EntityResolutionRun.status))
        .where(col(EntityResolutionRun.project_id) == project_id)
        .where(col(EntityResolutionRun.entity_type_name) == entity_type_name)
        .where(*root_run_clauses())
        .where(recorded.is_not(None))
        .order_by(col(EntityResolutionRun.created_at).desc())
        .limit(_MAX_FAILED_REQUESTS)
    ).all()
    if not latest or latest[0][0] != digest:
        return False
    return (
        len(latest) == _MAX_FAILED_REQUESTS
        and all(asked == digest and status == RESOLUTION_RUN_FAILED for asked, status in latest)
        or latest[0][1] != RESOLUTION_RUN_FAILED
    )


__all__ = ["LINKED_RECORDS_TRIGGER", "request_linked_record_runs"]
