"""Share governed inputs inside one read-only card preparation view."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from sqlalchemy import event, text
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.insights.service import screened_properties
from backend.modules.permissions.disclosure import is_public_disclosure

MAX_CONTEXT_ENTITIES = 2_000


@dataclass(frozen=True, repr=False)
class BriefReadContext:
    session: Session
    transaction: Any
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    ambient_tenant_id: uuid.UUID | None
    branch_id: uuid.UUID | None
    principal: AccessPrincipal | None
    public: bool
    covered: frozenset[uuid.UUID]
    #: Covered entities the connection could read.
    entities: Mapping[uuid.UUID, Entity]
    #: Their properties as this reader may see them; a missing id is withheld.
    screened: Mapping[uuid.UUID, dict[str, Any]]
    valid: list[bool]

    def covers(
        self,
        session: Session,
        project: Project,
        *,
        entity_ids: Iterable[uuid.UUID],
    ) -> bool:
        return (
            self.valid[0]
            and self.session is session
            and session.get_transaction() is self.transaction
            and not (session.new or session.dirty or session.deleted)
            and self.project_id == project.id
            and self.tenant_id == project.tenant_id
            and self.ambient_tenant_id == get_tenant_id()
            and self.branch_id == current_project_branch_id()
            and self.principal == get_access_principal()
            and self.public == is_public_disclosure()
            and self.covered.issuperset(entity_ids)
        )


def brief_read_context(
    session: Session,
    *,
    project: Project,
    entity_ids: Iterable[uuid.UUID],
) -> BriefReadContext | None:
    """Resolve the covered entities and their screened properties once.

    The shared view is usable only in this repeatable-read transaction and for
    exactly this principal, disclosure, project, branch and covered IDs: the
    connection's row-level security decided what it read. The database
    enforces read-only mode; writes or unclassified SQL invalidate it
    conservatively. Larger sets use the existing per-card reads in full rather
    than keeping an unbounded property graph in memory.
    """
    ids = frozenset(entity_ids)
    if len(ids) > MAX_CONTEXT_ENTITIES:
        return None
    connection = session.connection()
    if connection.get_isolation_level() != "REPEATABLE READ":
        return None
    if session.execute(text("SHOW transaction_read_only")).scalar_one() != "on":
        return None
    entities = {
        entity.id: entity
        for entity in session.exec(
            select(Entity)
            .where(col(Entity.id).in_(ids))
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.tenant_id) == project.tenant_id)
        )
    }
    screened = screened_properties(session, project.id, list(entities.values()))
    valid = [True]

    def invalidate_flush(*args):
        valid[0] = False

    def invalidate_statement(_conn, _cursor, _statement, _parameters, context, _many):
        compiled = context.compiled
        if compiled is None or not compiled.statement.is_select:
            command = _statement.lstrip().split(None, 1)
            # The database rejects writes inside SELECT/WITH as well as DML.
            # Other commands can change the connection's authority or view.
            if not command or command[0].upper() not in {"SELECT", "WITH"}:
                valid[0] = False

    event.listen(session, "before_flush", invalidate_flush)
    event.listen(connection, "before_cursor_execute", invalidate_statement)
    return BriefReadContext(
        session=session,
        transaction=session.get_transaction(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        ambient_tenant_id=get_tenant_id(),
        branch_id=current_project_branch_id(),
        principal=get_access_principal(),
        public=is_public_disclosure(),
        covered=ids,
        entities=entities,
        screened=screened,
        valid=valid,
    )
