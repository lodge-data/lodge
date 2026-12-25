"""Tests for the export-controls compliance gate."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.compliance.export_controls import (
    ExportControls,
    ExportControlsError,
    assert_export_controls_cleared,
    clear_export_controls,
    get_export_controls,
    set_export_controls,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def non_admin_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"ec-unprivileged-{uuid.uuid4()}@example.com",
        display_name="EC Probe",
        is_active=True,
        is_admin=False,
        us_person_certified=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def us_person_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"ec-uscert-{uuid.uuid4()}@example.com",
        display_name="US Certified",
        is_active=True,
        is_admin=False,
        us_person_certified=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestGetSetExportControls:
    def test_unclassified_returns_none(self, db_session: Session, project: Project) -> None:
        assert get_export_controls(db_session, project.id) is None

    def test_set_and_get_roundtrip(self, db_session: Session, project: Project) -> None:
        set_export_controls(
            db_session,
            project.id,
            ExportControls(classification="ITAR", justification="optical telescope data"),
        )
        db_session.commit()
        db_session.refresh(project)
        got = get_export_controls(db_session, project.id)
        assert got is not None
        assert got.classification == "ITAR"
        assert got.justification == "optical telescope data"

    def test_clear_returns_to_unclassified(self, db_session: Session, project: Project) -> None:
        set_export_controls(db_session, project.id, ExportControls(classification="EAR"))
        db_session.commit()
        clear_export_controls(db_session, project.id)
        db_session.commit()
        assert get_export_controls(db_session, project.id) is None

    def test_missing_project_raises(self, db_session: Session) -> None:
        with pytest.raises(ExportControlsError):
            get_export_controls(db_session, uuid.uuid4())
        with pytest.raises(ExportControlsError):
            set_export_controls(
                db_session,
                uuid.uuid4(),
                ExportControls(classification="ITAR"),
            )

    def test_pydantic_rejects_unknown_classification(self) -> None:
        import pydantic

        with pytest.raises(pydantic.ValidationError):
            ExportControls.model_validate({"classification": "UNOBTANIUM"})


class TestAssertExportControlsCleared:
    def test_unclassified_project_always_passes(
        self,
        db_session: Session,
        project: Project,
        non_admin_user: User,
    ) -> None:
        assert_export_controls_cleared(db_session, project.id, non_admin_user.id)

    def test_classification_none_passes(
        self,
        db_session: Session,
        project: Project,
        non_admin_user: User,
    ) -> None:
        """``none`` is the operator-reviewed-as-unrestricted state
        — distinct from null (not yet reviewed). Both pass."""
        set_export_controls(db_session, project.id, ExportControls(classification="none"))
        db_session.commit()
        assert_export_controls_cleared(db_session, project.id, non_admin_user.id)

    def test_itar_blocks_uncertified_user(
        self,
        db_session: Session,
        project: Project,
        non_admin_user: User,
    ) -> None:
        set_export_controls(db_session, project.id, ExportControls(classification="ITAR"))
        db_session.commit()
        with pytest.raises(ExportControlsError) as excinfo:
            assert_export_controls_cleared(db_session, project.id, non_admin_user.id)
        # Error string must NOT reveal the classification — same
        # message whether ITAR or EAR (enumeration-oracle defense).
        msg = str(excinfo.value).lower()
        assert "itar" not in msg
        assert "ear" not in msg
        assert "export controls" in msg or "access denied" in msg

    def test_itar_allows_us_person(
        self,
        db_session: Session,
        project: Project,
        us_person_user: User,
    ) -> None:
        set_export_controls(db_session, project.id, ExportControls(classification="ITAR"))
        db_session.commit()
        # Must not raise.
        assert_export_controls_cleared(db_session, project.id, us_person_user.id)

    def test_itar_allows_admin_even_without_cert(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        """Admin bypass: deployment admins have full-deployment
        access already — the export-controls gate assumes they've
        cleared whatever out-of-band check the operator runs on
        their own."""
        set_export_controls(db_session, project.id, ExportControls(classification="ITAR"))
        db_session.commit()
        assert admin_user.is_admin is True
        assert_export_controls_cleared(db_session, project.id, admin_user.id)

    def test_itar_allows_project_owner(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        """Project owner bypass — the owner is the operator-of-record
        for the classification, so they can always read their own
        data. Here the project fixture is owned by ``admin_user``
        so we verify the owner-code-path directly by demoting them
        to non-admin for the duration of the check."""
        set_export_controls(db_session, project.id, ExportControls(classification="EAR"))
        admin_user.is_admin = False
        admin_user.us_person_certified = False
        db_session.add(admin_user)
        db_session.commit()
        try:
            assert_export_controls_cleared(db_session, project.id, admin_user.id)
        finally:
            admin_user.is_admin = True
            db_session.add(admin_user)
            db_session.commit()

    def test_other_classification_also_blocks(
        self,
        db_session: Session,
        project: Project,
        non_admin_user: User,
    ) -> None:
        """``other`` is the escape hatch for non-ITAR/non-EAR
        regimes (NNPI, dual-use). Must also block uncertified
        access — otherwise operators who classify as ``other``
        get silent unenforcement."""
        set_export_controls(db_session, project.id, ExportControls(classification="other"))
        db_session.commit()
        with pytest.raises(ExportControlsError):
            assert_export_controls_cleared(db_session, project.id, non_admin_user.id)

    def test_unknown_user_blocks(self, db_session: Session, project: Project) -> None:
        """A stale user_id (deleted account) on a classified
        project should fail closed. Failing open would let any
        UUID with permissions past the gate the moment the real
        user was deleted."""
        set_export_controls(db_session, project.id, ExportControls(classification="ITAR"))
        db_session.commit()
        with pytest.raises(ExportControlsError):
            assert_export_controls_cleared(db_session, project.id, uuid.uuid4())
