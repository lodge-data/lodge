"""Term relationship helpers.

Writes both directions for symmetric types (``synonym``, ``related``)
and the directed inverse pair for ``broader``/``narrower``. Readers
use the reverse index so "what's related to this?" is O(index-seek)
regardless of which direction the row was written in.
"""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.term_relationships import TermRelationship

RelationshipType = Literal["synonym", "related", "broader", "narrower"]

RELATIONSHIP_TYPES: tuple[str, ...] = ("synonym", "related", "broader", "narrower")

_SYMMETRIC: frozenset[str] = frozenset({"synonym", "related"})

# Directed inverse pairs. Writing broader A→B also writes narrower B→A
# so the reverse-lookup "what's broader than B?" finds A via the
# narrower index without an OR branch.
_INVERSE: dict[str, str] = {
    "broader": "narrower",
    "narrower": "broader",
}


class UnknownRelationshipTypeError(ValueError):
    """Raised when a caller passes a type the evaluator doesn't know."""


def _validate(relationship_type: str) -> None:
    if relationship_type not in RELATIONSHIP_TYPES:
        raise UnknownRelationshipTypeError(
            f"Unknown relationship_type {relationship_type!r}. "
            f"Valid: {', '.join(RELATIONSHIP_TYPES)}"
        )


def _upsert(
    session: Session,
    *,
    term_id: uuid.UUID,
    related_term_id: uuid.UUID,
    relationship_type: str,
    tenant_id: Optional[uuid.UUID],
) -> TermRelationship:
    """Single-trip idempotent insert — same pattern as record_edge."""
    values = {
        "id": uuid.uuid4(),
        "tenant_id": tenant_id,
        "project_branch_id": current_project_branch_id(),
        "term_id": term_id,
        "related_term_id": related_term_id,
        "relationship_type": relationship_type,
    }
    insert_stmt = pg_insert(TermRelationship).values(**values)
    upsert_stmt = insert_stmt.on_conflict_do_update(
        index_elements=[
            "tenant_id",
            "term_id",
            "related_term_id",
            "relationship_type",
            "project_branch_id",
        ],
        set_={"relationship_type": insert_stmt.excluded.relationship_type},
    ).returning(TermRelationship)
    row = session.scalars(upsert_stmt).one()
    session.refresh(row)
    return row


def link_terms(
    session: Session,
    *,
    term_id: uuid.UUID,
    related_term_id: uuid.UUID,
    relationship_type: str,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[TermRelationship]:
    """Create the relationship. For symmetric types (``synonym``,
    ``related``) writes both directions. For directed types
    (``broader``/``narrower``) writes the inverse pair so the
    reverse lookup works with a single index hit.

    Returns the rows written (1 or 2).
    """
    _validate(relationship_type)
    if term_id == related_term_id:
        raise ValueError("A term can't relate to itself")
    rows: list[TermRelationship] = []
    rows.append(
        _upsert(
            session,
            term_id=term_id,
            related_term_id=related_term_id,
            relationship_type=relationship_type,
            tenant_id=tenant_id,
        )
    )
    if relationship_type in _SYMMETRIC:
        rows.append(
            _upsert(
                session,
                term_id=related_term_id,
                related_term_id=term_id,
                relationship_type=relationship_type,
                tenant_id=tenant_id,
            )
        )
    elif relationship_type in _INVERSE:
        rows.append(
            _upsert(
                session,
                term_id=related_term_id,
                related_term_id=term_id,
                relationship_type=_INVERSE[relationship_type],
                tenant_id=tenant_id,
            )
        )
    return rows


def unlink_terms(
    session: Session,
    *,
    term_id: uuid.UUID,
    related_term_id: uuid.UUID,
    relationship_type: str,
    tenant_id: Optional[uuid.UUID] = None,
) -> int:
    """Remove the relationship + its implied counterpart.

    Returns the number of rows deleted (0, 1, or 2).
    """
    _validate(relationship_type)
    pairs: list[tuple[uuid.UUID, uuid.UUID, str]] = [(term_id, related_term_id, relationship_type)]
    if relationship_type in _SYMMETRIC:
        pairs.append((related_term_id, term_id, relationship_type))
    elif relationship_type in _INVERSE:
        pairs.append((related_term_id, term_id, _INVERSE[relationship_type]))
    deleted = 0
    for t, r, kind in pairs:
        stmt = (
            select(TermRelationship)
            .where(col(TermRelationship.term_id) == t)
            .where(col(TermRelationship.related_term_id) == r)
            .where(col(TermRelationship.relationship_type) == kind)
        )
        if tenant_id is None:
            stmt = stmt.where(col(TermRelationship.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(TermRelationship.tenant_id) == tenant_id)
        row = session.scalars(stmt).one_or_none()
        if row is not None:
            session.delete(row)
            deleted += 1
    session.flush()
    return deleted


def relationships_for_term(
    session: Session,
    term_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[TermRelationship]:
    """Every outgoing relationship for the term.

    Because symmetric types write both sides and directed types
    write the inverse, a caller can pull "everything about this
    term" from the forward index alone — no need to OR against
    related_term_id.
    """
    stmt = (
        select(TermRelationship)
        .where(col(TermRelationship.term_id) == term_id)
        .order_by(
            col(TermRelationship.relationship_type).asc(),
            col(TermRelationship.created_at).asc(),
        )
    )
    if tenant_id is None:
        stmt = stmt.where(col(TermRelationship.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TermRelationship.tenant_id) == tenant_id)
    return list(session.scalars(stmt).all())
