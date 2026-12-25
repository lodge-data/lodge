"""What a run may match in another project, decided when the run reads its targets.

A relationship may target another project of the tenant. The person who saved
the mapping was checked then (``foreign_targets.require_readable_foreign_targets``),
but that person can lose the project later and the owning project can restrict
records after the mapping was saved. The materialization worker runs without
row-level security, so each run checks again, for the people it acts for: the
person who approved the mapping version and, when a person started the run,
that person too.

* Each of them must hold ``ontology.data.read`` on the target project now.
  Otherwise the relationship matches nothing: every target it names is counted
  as unresolved with the reason ``TARGET_PROJECT_NOT_READABLE``.
* A target entity matches only when every one of them may read it now: it has
  no access requirement, or its access tuple is one each of them sees, exactly
  as row-level security decides for them.
* An unresolved target of another project is reported by count and one
  value-free reason per relationship type, never by the values the row named:
  the run's report must not tell its readers which records the other project
  holds, has deleted, or restricts.

A mapping version with no approver, run with no person, matches no targets in
another project: nobody can vouch for the read. The answer is computed once per
target project per run (one capability check and one read of visible tuples per
person), never per row. Same-project targets never reach this module.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import _ResolvedRelationshipMapping

#: The reason an unresolved target of another project is reported with.
FOREIGN_TARGET_UNRESOLVED = "target not resolved"
#: The reason when the people the run acts for cannot read the target project.
TARGET_PROJECT_NOT_READABLE = "target project not readable"

_VISIBLE_TUPLES_SQL = text(
    "SELECT tuple_id FROM principal_visible_tuples "
    "WHERE project_id = :project AND principal_kind = 'user' AND principal_id = :principal"
)


@dataclass(frozen=True)
class ForeignTargetAccess:
    """Whether a run may read another project, and the access tuples it may match."""

    readable: bool
    tuple_ids: frozenset[uuid.UUID] = frozenset()

    @property
    def unresolved_reason(self) -> str:
        return FOREIGN_TARGET_UNRESOLVED if self.readable else TARGET_PROJECT_NOT_READABLE


_UNREADABLE = ForeignTargetAccess(readable=False)


def responsible_principals(source_mapping: Any, run: Any) -> tuple[uuid.UUID, ...]:
    """The approver of the mapping version, then the person who started the run."""

    principals: list[uuid.UUID] = []
    for candidate in (
        getattr(source_mapping, "approved_by", None),
        getattr(run, "actor_id", None),
    ):
        if candidate is not None and candidate not in principals:
            principals.append(candidate)
    return tuple(principals)


@dataclass
class ForeignTargetAccessCache:
    """One answer per target project for the life of one run.

    Nothing is read until a target of another project is asked about, so a run
    whose targets are all its own project's pays nothing.
    """

    session: Session
    principals: Callable[[], tuple[uuid.UUID, ...]]
    _answers: dict[uuid.UUID, ForeignTargetAccess] = field(default_factory=dict, init=False)

    @classmethod
    def for_run(cls, session: Session, *, source_mapping: Any, run: Any):
        return cls(session, lambda: responsible_principals(source_mapping, run))

    @classmethod
    def for_mapping_id(cls, session: Session, *, mapping_id: uuid.UUID, run: Any):
        return cls(
            session,
            lambda: responsible_principals(session.get(TabularOntologyMapping, mapping_id), run),
        )

    def get(self, project_id: uuid.UUID) -> ForeignTargetAccess:
        answer = self._answers.get(project_id)
        if answer is None:
            answer = foreign_target_access(
                self.session, project_id=project_id, principals=self.principals()
            )
            self._answers[project_id] = answer
        return answer

    def readable_tuples(self) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
        """Tuple restrictions of every readable target project asked about so far."""

        return {
            project_id: answer.tuple_ids
            for project_id, answer in self._answers.items()
            if answer.readable
        }


def foreign_target_access(
    session: Session, *, project_id: uuid.UUID, principals: tuple[uuid.UUID, ...]
) -> ForeignTargetAccess:
    """What every one of ``principals`` may read of ``project_id`` now."""

    project = session.get(Project, project_id)
    if project is None or not principals:
        return _UNREADABLE
    visible: frozenset[uuid.UUID] | None = None
    for principal_id in principals:
        user = session.get(User, principal_id)
        if user is None or not user.is_active:
            return _UNREADABLE
        # The user row, not a bare id, so a deployment administrator resolves as one.
        authz = resolve_project_authz(session, project_id, user)
        if authz is None or not authz.can("ontology.data.read"):
            return _UNREADABLE
        held = _visible_tuples(session, project, principal_id)
        visible = held if visible is None else visible & held
    return ForeignTargetAccess(readable=True, tuple_ids=visible or frozenset())


def withheld_relationship(
    relationship: dict[str, Any], target_mapping: TabularOntologyMapping
) -> _ResolvedRelationshipMapping:
    """A direct relationship into a project the run may not read: it matches nothing."""

    return _ResolvedRelationshipMapping(
        relationship=relationship,
        target_mapping=target_mapping,
        target_entities_by_row_key={},
        direct_target_entities_by_identity={},
        foreign_unresolved_reason=TARGET_PROJECT_NOT_READABLE,
    )


def _visible_tuples(
    session: Session, project: Project, principal_id: uuid.UUID
) -> frozenset[uuid.UUID]:
    """The access tuples of ``project`` that row-level security shows the person.

    The read runs as that person, so it answers the same under row-level security
    as on the worker's system connection, where the filter alone decides.
    """

    principal = AccessPrincipal("user", str(principal_id))
    with tenant_scope(project.tenant_id), principal_scope(principal):
        rows = session.execute(
            _VISIBLE_TUPLES_SQL, {"project": project.id, "principal": str(principal_id)}
        ).scalars()
        return frozenset(uuid.UUID(str(tuple_id)) for tuple_id in rows)


__all__ = [
    "FOREIGN_TARGET_UNRESOLVED",
    "TARGET_PROJECT_NOT_READABLE",
    "ForeignTargetAccess",
    "ForeignTargetAccessCache",
    "foreign_target_access",
    "responsible_principals",
    "withheld_relationship",
]
