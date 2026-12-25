"""Direct public-release policy gate coverage."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.compliance.policy import (
    PublicReleaseForbiddenError,
    assert_asset_publicly_releasable,
)
from backend.modules.share_links import issue_share_link, redeem_share_link
from backend.tests.integration.access.policy_enforcement_test_helpers import (
    flag_ear,
    flag_ferpa,
    flag_itar,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestPolicyGate:
    def test_unflagged_project_passes(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        assert_asset_publicly_releasable(db_session, "published_dataset", pub.id)

    def test_ferpa_project_blocks(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        flag_ferpa(db_session, project)
        with pytest.raises(PublicReleaseForbiddenError) as ei:
            assert_asset_publicly_releasable(db_session, "published_dataset", pub.id)
        assert ei.value.reason == "ferpa_protected"

    def test_itar_project_blocks(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        flag_itar(db_session, project)
        with pytest.raises(PublicReleaseForbiddenError) as ei:
            assert_asset_publicly_releasable(db_session, "published_dataset", pub.id)
        assert ei.value.reason == "export_controlled"

    def test_ear_project_blocks(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        flag_ear(db_session, project)
        with pytest.raises(PublicReleaseForbiddenError) as ei:
            assert_asset_publicly_releasable(db_session, "published_dataset", pub.id)
        assert ei.value.reason == "export_controlled"

    def test_classification_none_passes(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        project.export_controls = {"classification": "none"}
        db_session.add(project)
        db_session.commit()
        assert_asset_publicly_releasable(db_session, "published_dataset", pub.id)

    def test_missing_asset_passes(self, db_session: Session) -> None:
        assert_asset_publicly_releasable(db_session, "published_dataset", uuid.uuid4())

    def test_unbound_document_passes(self, db_session: Session) -> None:
        doc = Document(
            id=uuid.uuid4(),
            project_id=None,
            title="legacy-unbound",
            source_path="/legacy/doc",
        )
        db_session.add(doc)
        db_session.commit()
        assert_asset_publicly_releasable(db_session, "document", doc.id)

    def test_unbound_document_share_link_redeem_passes(self, db_session: Session) -> None:
        doc = Document(
            id=uuid.uuid4(),
            project_id=None,
            title="legacy-share",
            source_path="/legacy/share",
        )
        db_session.add(doc)
        db_session.commit()
        issued = issue_share_link(db_session, asset_kind="document", asset_id=doc.id)
        db_session.commit()
        redeem_share_link(db_session, plaintext=issued.plaintext)
