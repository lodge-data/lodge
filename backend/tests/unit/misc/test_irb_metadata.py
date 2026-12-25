"""Tests for IrbMetadata validators + compliance gate helpers."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from pydantic import ValidationError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import IrbMetadata, Project
from backend.modules.compliance import (
    IrbMetadataError,
    assert_protocol_active,
    get_irb_metadata,
    set_irb_metadata,
)

pytestmark = pytest.mark.unit


class TestIrbMetadataValidators:
    def test_happy_path(self) -> None:
        meta = IrbMetadata(
            protocol_number="IRB-2026-001",
            review_type="Expedited",
            institution="Univ of Example",
            principal_investigator="Jane Doe",
            approval_date=date(2026, 1, 1),
            expiration_date=date(2027, 1, 1),
            consent_basis="InformedConsent",
        )
        assert meta.protocol_number == "IRB-2026-001"
        assert meta.is_active(today=date(2026, 6, 1))

    def test_review_type_enum_enforced(self) -> None:
        IrbMetadata(review_type="FullBoard")
        with pytest.raises(ValidationError):
            IrbMetadata(review_type="MadeUpCategory")

    def test_consent_basis_enum_enforced(self) -> None:
        IrbMetadata(consent_basis="Deidentified")
        with pytest.raises(ValidationError):
            IrbMetadata(consent_basis="WhateverWasConvenient")

    def test_strip_text_fields(self) -> None:
        meta = IrbMetadata(
            protocol_number="  IRB-001  ",
            institution="   ",
            principal_investigator=" PI  ",
            notes=" long notes ",
        )
        assert meta.protocol_number == "IRB-001"
        # empty-after-strip → None so queries don't match on
        # "was set to whitespace-only".
        assert meta.institution is None
        assert meta.principal_investigator == "PI"
        assert meta.notes == "long notes"

    def test_minimal_metadata_accepted(self) -> None:
        # Every field is optional — a bare IrbMetadata() is valid.
        # Use case: project flagged as "IRB pending" with no
        # approval yet.
        IrbMetadata()


class TestIsActive:
    def _meta(self, **kwargs) -> IrbMetadata:
        return IrbMetadata(**kwargs)

    def test_no_approval_is_inactive(self) -> None:
        assert self._meta().is_active(today=date(2026, 6, 1)) is False

    def test_approval_in_future_is_inactive(self) -> None:
        meta = self._meta(approval_date=date(2027, 1, 1))
        assert meta.is_active(today=date(2026, 6, 1)) is False

    def test_within_window_is_active(self) -> None:
        meta = self._meta(
            approval_date=date(2026, 1, 1),
            expiration_date=date(2027, 1, 1),
        )
        assert meta.is_active(today=date(2026, 6, 1)) is True

    def test_expired_is_inactive(self) -> None:
        meta = self._meta(
            approval_date=date(2025, 1, 1),
            expiration_date=date(2026, 1, 1),
        )
        assert meta.is_active(today=date(2026, 6, 1)) is False

    def test_expiration_equals_today_is_inactive(self) -> None:
        # Boundary: expiration_date <= today means the protocol
        # has ended. Last day of validity is the day BEFORE
        # expiration_date.
        meta = self._meta(
            approval_date=date(2025, 1, 1),
            expiration_date=date(2026, 6, 1),
        )
        assert meta.is_active(today=date(2026, 6, 1)) is False

    def test_no_expiration_fails_closed(self) -> None:
        # IRB approvals are time-bounded (45 CFR §46.109(e)
        # continuing review). A missing expiration_date is a
        # forgotten-field bug, not "open-ended approval" — the
        # gate fails closed so operators get a visible error.
        meta = self._meta(approval_date=date(2025, 1, 1))
        assert meta.is_active(today=date(2027, 1, 1)) is False


def _seed_project(db_session: Session, admin_user: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        name="IRB test project",
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)
    return project


class TestServiceHelpers:
    def test_get_missing_project_raises(self, db_session: Session) -> None:
        missing_id = uuid.uuid4()
        with pytest.raises(IrbMetadataError, match="Project not found") as exc:
            get_irb_metadata(db_session, missing_id)
        # UUID must not appear in the user-visible message — it
        # would enable project enumeration through generic 403s.
        assert str(missing_id) not in str(exc.value)

    def test_get_returns_none_when_unpopulated(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        assert get_irb_metadata(db_session, project.id) is None

    def test_set_then_get_roundtrips(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        meta = IrbMetadata(
            protocol_number="IRB-2026-007",
            review_type="FullBoard",
            approval_date=date(2026, 1, 1),
            expiration_date=date(2027, 1, 1),
        )
        set_irb_metadata(db_session, project.id, meta)
        db_session.commit()
        got = get_irb_metadata(db_session, project.id)
        assert got is not None
        assert got.protocol_number == "IRB-2026-007"
        assert got.review_type == "FullBoard"
        assert got.approval_date == date(2026, 1, 1)

    def test_drifted_json_fails_loudly_on_read(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        project.irb_metadata = {"review_type": "NotARealCategory"}
        db_session.add(project)
        db_session.commit()
        with pytest.raises(ValidationError):
            get_irb_metadata(db_session, project.id)


class TestAssertProtocolActive:
    def test_unregulated_passes(self, db_session: Session, admin_user: User) -> None:
        # Project with no IRB metadata treated as unregulated
        # → gate passes silently.
        project = _seed_project(db_session, admin_user)
        assert_protocol_active(db_session, project.id)

    def test_no_approval_date_blocks(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        set_irb_metadata(
            db_session,
            project.id,
            IrbMetadata(protocol_number="PENDING"),
        )
        db_session.commit()
        with pytest.raises(IrbMetadataError, match="no approval date"):
            assert_protocol_active(db_session, project.id)

    def test_no_expiration_date_blocks(self, db_session: Session, admin_user: User) -> None:
        # Fail-closed: missing expiration_date is treated as a
        # forgotten field, not open-ended approval.
        project = _seed_project(db_session, admin_user)
        set_irb_metadata(
            db_session,
            project.id,
            IrbMetadata(approval_date=date(2025, 1, 1)),
        )
        db_session.commit()
        with pytest.raises(IrbMetadataError, match="no expiration date"):
            assert_protocol_active(db_session, project.id, today=date(2026, 6, 1))

    def test_future_approval_blocks(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        set_irb_metadata(
            db_session,
            project.id,
            IrbMetadata(
                approval_date=date.today() + timedelta(days=7),
                expiration_date=date.today() + timedelta(days=400),
            ),
        )
        db_session.commit()
        with pytest.raises(IrbMetadataError, match="not yet active"):
            assert_protocol_active(db_session, project.id)

    def test_expired_blocks(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        set_irb_metadata(
            db_session,
            project.id,
            IrbMetadata(
                approval_date=date(2025, 1, 1),
                expiration_date=date(2025, 12, 31),
            ),
        )
        db_session.commit()
        with pytest.raises(IrbMetadataError, match="expired"):
            assert_protocol_active(db_session, project.id, today=date(2026, 6, 1))

    def test_within_window_passes(self, db_session: Session, admin_user: User) -> None:
        project = _seed_project(db_session, admin_user)
        set_irb_metadata(
            db_session,
            project.id,
            IrbMetadata(
                approval_date=date(2025, 1, 1),
                expiration_date=date(2027, 1, 1),
            ),
        )
        db_session.commit()
        assert_protocol_active(db_session, project.id, today=date(2026, 6, 1))

    def test_missing_project_raises(self, db_session: Session) -> None:
        missing_id = uuid.uuid4()
        with pytest.raises(IrbMetadataError, match="Project not found") as exc:
            assert_protocol_active(db_session, missing_id)
        assert str(missing_id) not in str(exc.value)
