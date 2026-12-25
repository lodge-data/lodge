"""Contract/run/decision factories shared by the terminal-decision tests.

The three suites that exercise terminal decisions -- retry and convergence
scope, branch overlay, and contract-policy equivalence -- all need the same
minimal fixture: a contract, a run pinned to it, and a rejection attributed to
that run. Kept in one place so a change to the decision model is a single edit,
and so the suites cannot drift into disagreeing about what a "protected" or an
"automated" rejection looks like -- that distinction is the thing they test.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project


def make_contract(
    session: Session,
    project: Project,
    *,
    entity_type_name: str = "*",
    persist: bool = True,
    **overrides: Any,
) -> EntityResolutionContract:
    """``persist=False`` builds the row without writing it.

    Fingerprint tests only read attributes, and some of the columns they need to
    vary -- ``updated_by`` above all -- carry foreign keys to rows those tests
    have no reason to create.
    """

    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
        strategy="probabilistic_auto",
        **overrides,
    )
    if persist:
        session.add(contract)
        session.flush()
    return contract


def make_run(
    session: Session,
    project: Project,
    contract: EntityResolutionContract,
    *,
    status: str = "completed",
    cycle_run_id: uuid.UUID | None = None,
    evaluation_graph_revision_id: uuid.UUID | None = None,
) -> EntityResolutionRun:
    metadata: dict[str, Any] = (
        {"resolution_cycle": {"cycle_run_id": str(cycle_run_id)}} if cycle_run_id else {}
    )
    if evaluation_graph_revision_id is not None:
        metadata["evaluation_graph_revision_id"] = str(evaluation_graph_revision_id)
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=status,
        engine="learned_cross_encoder",
        metadata_json=metadata,
    )
    session.add(run)
    session.flush()
    return run


def make_rejection(
    session: Session,
    project: Project,
    run: EntityResolutionRun,
    *,
    automated: bool,
    pair_key: str | None = None,
) -> EntityResolutionDecision:
    """A rejection of one pair, either the model's or an operator's.

    ``automated=True`` stamps ``resolution_disposition='auto_applied'``, which
    is what makes the decision terminal only under its own policy;
    ``automated=False`` is an operator's durable cannot-link, terminal across
    every contract. Everything downstream of terminality keys on that one field,
    so the two are one flag apart on purpose.
    """

    if pair_key is None:
        left, right = sorted((uuid.uuid4(), uuid.uuid4()), key=str)
        pair_key = f"{left}:{right}"
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=run.entity_type_name,
        pair_key=pair_key,
        source_kind="learned_reject" if automated else "operator",
        evidence_label="distinct",
        evidence_value="model decision" if automated else "operator said never",
        status="rejected",
        protected=True,
        resolution_run_id=run.id,
        resolution_disposition="auto_applied" if automated else None,
    )
    session.add(decision)
    session.commit()
    return decision


__all__ = ["make_contract", "make_rejection", "make_run"]
