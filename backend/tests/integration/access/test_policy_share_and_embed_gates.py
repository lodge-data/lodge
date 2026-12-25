"""Share-link and embed-token policy gate coverage."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.embeds import (
    EmbedRedeemError,
    InvalidEmbedTokenError,
    issue_embed_token,
    redeem_embed_token,
)
from backend.modules.share_links import (
    InvalidShareLinkError,
    ShareRedeemError,
    issue_share_link,
    redeem_share_link,
)
from backend.tests.integration.access.policy_enforcement_test_helpers import (
    flag_ear,
    flag_ferpa,
    flag_itar,
    seed_document,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestShareLinkPolicyGate:
    def test_issue_blocked_when_ferpa(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        flag_ferpa(db_session, project)
        with pytest.raises(InvalidShareLinkError) as ei:
            issue_share_link(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
            )
        assert "ferpa" in str(ei.value).lower()

    def test_issue_blocked_when_itar(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        flag_itar(db_session, project)
        with pytest.raises(InvalidShareLinkError) as ei:
            issue_share_link(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
            )
        assert "export-control" in str(ei.value).lower()

    def test_issue_blocked_when_ear(self, db_session: Session, project: Project) -> None:
        doc = seed_document(db_session, project)
        flag_ear(db_session, project)
        with pytest.raises(InvalidShareLinkError):
            issue_share_link(
                db_session,
                asset_kind="document",
                asset_id=doc.id,
            )

    def test_issue_succeeds_on_unflagged_project(
        self, db_session: Session, project: Project
    ) -> None:
        pub = seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        assert issued.plaintext.startswith("exsh_")

    def test_redeem_blocked_after_flag_flipped(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        flag_ferpa(db_session, project)

        with pytest.raises(ShareRedeemError) as ei:
            redeem_share_link(db_session, plaintext=issued.plaintext)
        assert "policy" in str(ei.value).lower()

    def test_redeem_blocked_after_export_classified(
        self, db_session: Session, project: Project
    ) -> None:
        pub = seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        flag_itar(db_session, project)

        with pytest.raises(ShareRedeemError):
            redeem_share_link(db_session, plaintext=issued.plaintext)


class TestEmbedPolicyGate:
    def test_issue_blocked_when_ferpa(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        flag_ferpa(db_session, project)
        with pytest.raises(InvalidEmbedTokenError):
            issue_embed_token(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
            )

    def test_issue_blocked_when_itar(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        flag_itar(db_session, project)
        with pytest.raises(InvalidEmbedTokenError):
            issue_embed_token(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
            )

    def test_issue_succeeds_on_unflagged_project(
        self, db_session: Session, project: Project
    ) -> None:
        pub = seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        assert issued.plaintext.startswith("exemb_")

    def test_redeem_blocked_after_flag_flipped(self, db_session: Session, project: Project) -> None:
        pub = seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        flag_ferpa(db_session, project)

        with pytest.raises(EmbedRedeemError):
            redeem_embed_token(db_session, plaintext=issued.plaintext)

    def test_redeem_blocked_after_export_classified(
        self, db_session: Session, project: Project
    ) -> None:
        pub = seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        flag_itar(db_session, project)

        with pytest.raises(EmbedRedeemError):
            redeem_embed_token(db_session, plaintext=issued.plaintext)
