"""Tests for term relationship helpers."""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.term_relationships import TermRelationship
from backend.modules.glossary import (
    RELATIONSHIP_TYPES,
    UnknownRelationshipTypeError,
    create_term,
    delete_term,
    link_terms,
    relationships_for_term,
    unlink_terms,
)

pytestmark = pytest.mark.unit


class TestLinkTerms:
    def test_synonym_writes_both_directions(self, db_session: Session) -> None:
        a = create_term(db_session, term="Revenue")
        b = create_term(db_session, term="Sales")
        db_session.commit()
        rows = link_terms(
            db_session,
            term_id=a.id,
            related_term_id=b.id,
            relationship_type="synonym",
        )
        db_session.commit()
        assert len(rows) == 2
        # Both directions visible from either side's forward index.
        forward = relationships_for_term(db_session, a.id)
        reverse = relationships_for_term(db_session, b.id)
        assert {r.related_term_id for r in forward} == {b.id}
        assert {r.related_term_id for r in reverse} == {a.id}

    def test_related_writes_both_directions(self, db_session: Session) -> None:
        a = create_term(db_session, term="Pipeline")
        b = create_term(db_session, term="Workflow")
        db_session.commit()
        link_terms(
            db_session,
            term_id=a.id,
            related_term_id=b.id,
            relationship_type="related",
        )
        db_session.commit()
        assert len(relationships_for_term(db_session, a.id)) == 1
        assert len(relationships_for_term(db_session, b.id)) == 1

    def test_broader_writes_narrower_inverse(self, db_session: Session) -> None:
        parent = create_term(db_session, term="Vehicle")
        child = create_term(db_session, term="Car")
        db_session.commit()
        rows = link_terms(
            db_session,
            term_id=parent.id,
            related_term_id=child.id,
            relationship_type="broader",
        )
        db_session.commit()
        types = {r.relationship_type for r in rows}
        assert types == {"broader", "narrower"}

        # Child's forward index returns the narrower row.
        child_view = relationships_for_term(db_session, child.id)
        assert [r.relationship_type for r in child_view] == ["narrower"]
        assert child_view[0].related_term_id == parent.id

    def test_unknown_type_raises(self, db_session: Session) -> None:
        a = create_term(db_session, term="A")
        b = create_term(db_session, term="B")
        db_session.commit()
        with pytest.raises(UnknownRelationshipTypeError):
            link_terms(
                db_session,
                term_id=a.id,
                related_term_id=b.id,
                relationship_type="cousin",
            )

    def test_self_loop_rejected(self, db_session: Session) -> None:
        a = create_term(db_session, term="A")
        db_session.commit()
        with pytest.raises(ValueError):
            link_terms(
                db_session,
                term_id=a.id,
                related_term_id=a.id,
                relationship_type="synonym",
            )

    def test_idempotent_on_repeat(self, db_session: Session) -> None:
        a = create_term(db_session, term="Same")
        b = create_term(db_session, term="Equal")
        db_session.commit()
        for _ in range(3):
            link_terms(
                db_session,
                term_id=a.id,
                related_term_id=b.id,
                relationship_type="synonym",
            )
        db_session.commit()
        rows = list(db_session.scalars(select(TermRelationship)).all())
        assert len(rows) == 2  # one per direction, not more

    def test_every_type_accepted(self, db_session: Session) -> None:
        a = create_term(db_session, term="X")
        b = create_term(db_session, term="Y")
        db_session.commit()
        for rt in RELATIONSHIP_TYPES:
            unlink_terms(
                db_session,
                term_id=a.id,
                related_term_id=b.id,
                relationship_type=rt,
            )
            link_terms(
                db_session,
                term_id=a.id,
                related_term_id=b.id,
                relationship_type=rt,
            )
        db_session.commit()


class TestUnlinkTerms:
    def test_removes_both_directions_for_symmetric(self, db_session: Session) -> None:
        a = create_term(db_session, term="Bye")
        b = create_term(db_session, term="Seeya")
        db_session.commit()
        link_terms(
            db_session,
            term_id=a.id,
            related_term_id=b.id,
            relationship_type="synonym",
        )
        db_session.commit()
        deleted = unlink_terms(
            db_session,
            term_id=a.id,
            related_term_id=b.id,
            relationship_type="synonym",
        )
        db_session.commit()
        assert deleted == 2
        assert relationships_for_term(db_session, a.id) == []
        assert relationships_for_term(db_session, b.id) == []

    def test_removes_inverse_for_broader(self, db_session: Session) -> None:
        big = create_term(db_session, term="Big")
        small = create_term(db_session, term="Small")
        db_session.commit()
        link_terms(
            db_session,
            term_id=big.id,
            related_term_id=small.id,
            relationship_type="broader",
        )
        db_session.commit()
        deleted = unlink_terms(
            db_session,
            term_id=big.id,
            related_term_id=small.id,
            relationship_type="broader",
        )
        db_session.commit()
        assert deleted == 2

    def test_missing_returns_zero(self, db_session: Session) -> None:
        a = create_term(db_session, term="A")
        b = create_term(db_session, term="B")
        db_session.commit()
        assert (
            unlink_terms(
                db_session,
                term_id=a.id,
                related_term_id=b.id,
                relationship_type="synonym",
            )
            == 0
        )


class TestCascadeOnTermDelete:
    def test_term_delete_cascades_to_relationships(self, db_session: Session) -> None:
        a = create_term(db_session, term="Doomed")
        b = create_term(db_session, term="Surviving")
        db_session.commit()
        link_terms(
            db_session,
            term_id=a.id,
            related_term_id=b.id,
            relationship_type="synonym",
        )
        db_session.commit()

        delete_term(db_session, a.id)
        db_session.commit()

        rows = list(db_session.scalars(select(TermRelationship)).all())
        assert rows == []
