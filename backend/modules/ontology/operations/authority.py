"""Operation effects use the current access of the person who approved them."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

from sqlmodel import Session

from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.errors import OperationPolicyError

_REPORT_KEYS = frozenset({"source_writeback", "not_applied", "replaced_hand_edits"})


def writing_actor_id(run: OntologyOperationRun) -> uuid.UUID | None:
    """Approval releases the effects; ungated runs use their executor or proposer."""
    return run.approved_by or run.executed_by or run.proposed_by


def run_authorizing_capabilities(session: Session, run: OntologyOperationRun) -> frozenset[str]:
    actor_id = writing_actor_id(run)
    actor = session.get(User, actor_id, populate_existing=True) if actor_id is not None else None
    if (
        actor is None
        or not actor.is_active
        or (actor.tenant_id != run.tenant_id and not (actor.is_admin and actor.tenant_id is None))
    ):
        return frozenset()
    from backend.core.authz.memo import authz_memo_scope

    with authz_memo_scope():
        authz = resolve_project_authz(session, run.project_id, actor)
    return authz.capabilities if authz is not None else frozenset()


def run_write_authority(session: Session, run: OntologyOperationRun) -> Literal["principal"]:
    """A missing or departed authorizer never turns a person's run into system work."""
    if not run_authorizing_capabilities(session, run):
        raise OperationPolicyError("Reassign this operation to an active project member")
    return "principal"


@contextmanager
def run_effect_scope(session: Session, run: OntologyOperationRun) -> Iterator[None]:
    """Re-stamp governed SQL reads and writes as the run's current authorizer.

    Source write-backs the effects queue (``source_writeback.scope``) are sent
    when every effect succeeded, before the run's savepoint closes; what they
    did is reported on ``run.result["source_writeback"]``, beside the values
    the record did not take (``not_applied``) and the hand edits a person's
    decision replaced (``replaced_hand_edits``).
    """
    from backend.modules.ontology.source_writeback.scope import source_writeback_scope

    actor_id = writing_actor_id(run)
    run_write_authority(session, run)
    with tenant_scope(run.tenant_id), principal_scope(AccessPrincipal("user", str(actor_id))):
        with source_writeback_scope(session) as pending:
            yield
            session.flush()
        reported = {
            "source_writeback": pending.outcomes,
            "not_applied": pending.not_applied,
            "replaced_hand_edits": [
                _without_other_records_values(run, edit) for edit in pending.replaced_hand_edits
            ],
        }
        if any(reported.values()):
            result = dict(run.result or {})
            result.update(
                {key: [*result.get(key, []), *items] for key, items in reported.items() if items}
            )
            run.result = result
            session.add(run)


def _without_other_records_values(
    run: OntologyOperationRun, edit: dict[str, Any]
) -> dict[str, Any]:
    """A run's result answers to the target's access, so it holds only the target's old values.

    A linked record's replaced value is kept in that record's edit ledger.
    """
    if edit["entity_id"] == str(run.target_entity_id):
        return edit
    return {key: value for key, value in edit.items() if key != "previous_value"}


def run_reports(run: OntologyOperationRun) -> dict[str, Any]:
    """What ``run_effect_scope`` reported so far, for a result rebuilt from scratch."""
    return {key: value for key, value in (run.result or {}).items() if key in _REPORT_KEYS}


__all__ = [
    "run_authorizing_capabilities",
    "run_effect_scope",
    "run_reports",
    "run_write_authority",
    "writing_actor_id",
]
