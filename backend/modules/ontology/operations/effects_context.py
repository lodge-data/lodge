"""Shared per-execution scratch state for typed graph effects."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.errors import OperationValidationError

#: The run columns that name a person an effect may bind by name.
RunPersonField = Literal["proposed_by", "approved_by", "executed_by"]
_RUN_PEOPLE: dict[str, Callable[[OntologyOperationRun], uuid.UUID | None]] = {
    "proposed_by": lambda run: run.proposed_by,
    "approved_by": lambda run: run.approved_by,
    "executed_by": lambda run: run.executed_by,
}


class _EffectContext:
    def __init__(self, *, target: Entity, session: Session | None = None) -> None:
        self.session = session
        self.target = target
        self.created_entities: dict[str, Entity] = {}
        #: One timestamp for every effect in this execution, so a schema that
        #: binds ``{"run": "executed_at"}`` twice writes the same instant.
        self.applied_at = datetime.now(timezone.utc)
        #: The run's proposer, approver and executor display names, read once
        #: per execution however many effects or items bind them.
        self._run_user_names: dict[uuid.UUID, str | None] = {}

    def target_properties(self, names: Collection[str]) -> dict[str, Any]:
        from backend.modules.ontology.operations.protected_values import effect_properties

        if self.session is None:
            raise OperationValidationError("effect property reads require a governed session")
        return effect_properties(self.session, self.target, names)

    def run_user_name(self, run: OntologyOperationRun, field: RunPersonField) -> str | None:
        """The display name of the person ``run.<field>`` names, or None."""
        from backend.modules.ontology.operations.run_users import display_name, users_in_scope

        user_id = _RUN_PEOPLE[field](run)
        if user_id is None:
            return None
        names = self._run_user_names
        if user_id not in names:
            if self.session is None:
                raise OperationValidationError("effect name bindings require a governed session")
            people = {
                uid for person in _RUN_PEOPLE.values() if (uid := person(run)) is not None
            } - names.keys()
            users = users_in_scope(self.session, [run], people)
            names.update({person: display_name(users, person) for person in people})
        return names[user_id]
