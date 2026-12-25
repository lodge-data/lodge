"""Integration tests for share links."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.apps.asset_share_links_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestService:
    def test_issue_no_password(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        assert issued.plaintext.startswith("exsh_")
        # exsh_ (5) + 48 hex chars (24 random bytes) = 53 total.
        assert len(issued.plaintext) == 53
        assert issued.has_password is False
        # DB stores hash only.
        row = db_session.get(AssetShareLink, issued.id)
        assert row is not None
        assert row.password_hash is None
        assert len(row.token_hash) == 64

    def test_issue_with_password_stores_bcrypt_hash(
        self, db_session: Session, project: Project
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="hunter2",
        )
        db_session.commit()
        assert issued.has_password is True
        row = db_session.get(AssetShareLink, issued.id)
        assert row is not None
        assert row.password_hash is not None
        # bcrypt hashes start with $2b$ (or $2a$/$2y$).
        assert row.password_hash.startswith("$2")
        # Plaintext must NOT appear in the stored hash.
        assert "hunter2" not in row.password_hash

    def test_issue_rejects_non_shareable_kind(self, db_session: Session) -> None:
        for bad in ("entity", "network_mapping"):
            with pytest.raises(InvalidShareLinkError):
                issue_share_link(db_session, asset_kind=bad, asset_id=uuid.uuid4())

    def test_issue_rejects_missing_asset(self, db_session: Session) -> None:
        with pytest.raises(InvalidShareLinkError):
            issue_share_link(db_session, asset_kind="published_dataset", asset_id=uuid.uuid4())

    def test_issue_rejects_empty_password(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        with pytest.raises(InvalidShareLinkError):
            issue_share_link(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
                password="",
            )

    def test_issue_rejects_oversized_password(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        with pytest.raises(InvalidShareLinkError):
            issue_share_link(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
                password="x" * 1024,
            )

    def test_issue_rejects_past_expiry(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        with pytest.raises(InvalidShareLinkError):
            issue_share_link(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
                expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            )

    def test_issue_document_kind_accepted(self, db_session: Session, project: Project) -> None:
        # Share links now expand beyond the published_dataset-only kind.
        doc = _seed_document(db_session, project)
        issued = issue_share_link(db_session, asset_kind="document", asset_id=doc.id)
        db_session.commit()
        assert issued.asset_kind == "document"

    def test_redeem_no_password_round_trip(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        row = redeem_share_link(db_session, plaintext=issued.plaintext)
        assert row.asset_kind == "published_dataset"
        assert row.view_count == 1

    def test_redeem_with_correct_password(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="correct horse battery staple",
        )
        db_session.commit()
        row = redeem_share_link(
            db_session,
            plaintext=issued.plaintext,
            password="correct horse battery staple",
        )
        assert row.view_count == 1

    def test_redeem_wrong_password_raises_distinct_error(
        self, db_session: Session, project: Project
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="correct horse",
        )
        db_session.commit()
        with pytest.raises(ShareWrongPasswordError):
            redeem_share_link(db_session, plaintext=issued.plaintext, password="wrong")

    def test_redeem_password_required_but_absent_raises(
        self, db_session: Session, project: Project
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="hunter2",
        )
        db_session.commit()
        with pytest.raises(ShareWrongPasswordError):
            redeem_share_link(db_session, plaintext=issued.plaintext, password=None)

    def test_redeem_empty_password_pays_bcrypt_cost(
        self, db_session: Session, project: Project
    ) -> None:
        # /security regression: empty / missing password must
        # NOT short-circuit before bcrypt — the latency delta
        # would leak "this token has a password". Both inputs
        # pay the bcrypt cost; both raise the same error.
        import time

        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            password="hunter2",
        )
        db_session.commit()
        # Time the empty-password path.
        start = time.perf_counter()
        with pytest.raises(ShareWrongPasswordError):
            redeem_share_link(db_session, plaintext=issued.plaintext, password="")
        empty_elapsed = time.perf_counter() - start
        # Time the wrong-password path.
        start = time.perf_counter()
        with pytest.raises(ShareWrongPasswordError):
            redeem_share_link(db_session, plaintext=issued.plaintext, password="wrong")
        wrong_elapsed = time.perf_counter() - start
        # Both paths must have called bcrypt — assert each took
        # at least 10ms (bcrypt cost factor 12 default ≈ 100ms).
        # The 10ms floor is generous to cover slower CI runners.
        assert empty_elapsed > 0.01, (
            f"empty-password path completed in {empty_elapsed * 1000:.1f}ms "
            "— suggests bcrypt was not called (timing oracle)"
        )
        assert wrong_elapsed > 0.01

    def test_redeem_password_ignored_when_not_set(
        self, db_session: Session, project: Project
    ) -> None:
        # If the link was issued without a password, supplying
        # one anyway must NOT cause the redeem to fail.
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        row = redeem_share_link(db_session, plaintext=issued.plaintext, password="ignored")
        assert row.view_count == 1

    def test_redeem_unknown_token_raises(self, db_session: Session) -> None:
        with pytest.raises(ShareRedeemError):
            redeem_share_link(db_session, plaintext="exsh_" + ("a" * 48))

    def test_redeem_wrong_prefix_raises(self, db_session: Session) -> None:
        # An embed token (exemb_) or API key (exk_) pasted into
        # the share slot. Generic error so the response isn't a
        # namespace oracle.
        with pytest.raises(ShareRedeemError):
            redeem_share_link(db_session, plaintext="exemb_" + ("a" * 48))
        with pytest.raises(ShareRedeemError):
            redeem_share_link(db_session, plaintext="exk_" + ("a" * 48))

    def test_redeem_expired_raises(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=1),
        )
        db_session.commit()
        # Backdate to force expiry.
        row = db_session.get(AssetShareLink, issued.id)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.add(row)
        db_session.commit()
        with pytest.raises(ShareRedeemError):
            redeem_share_link(db_session, plaintext=issued.plaintext)

    def test_redeem_view_cap_enforced_atomically(
        self, db_session: Session, project: Project
    ) -> None:
        # /security: same atomic UPDATE shape as the embed-token redeem path.
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            max_views=2,
        )
        db_session.commit()
        redeem_share_link(db_session, plaintext=issued.plaintext)
        redeem_share_link(db_session, plaintext=issued.plaintext)
        with pytest.raises(ShareRedeemError):
            redeem_share_link(db_session, plaintext=issued.plaintext)

    def test_redeem_revoked_raises(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        revoke_share_link(db_session, link_id=issued.id, tenant_id=None)
        db_session.commit()
        with pytest.raises(ShareRedeemError):
            redeem_share_link(db_session, plaintext=issued.plaintext)

    def test_revoke_idempotent(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        assert revoke_share_link(db_session, link_id=issued.id, tenant_id=None) is True
        assert revoke_share_link(db_session, link_id=issued.id, tenant_id=None) is True

    def test_revoke_unknown_returns_false(self, db_session: Session) -> None:
        assert revoke_share_link(db_session, link_id=uuid.uuid4(), tenant_id=None) is False

    def test_revoke_tenant_caller_cannot_touch_null_tenant_row(
        self, db_session: Session, project: Project
    ) -> None:
        # /simplify regression mirrored from the embed-token path — strict
        # equality on tenant_id, including NULL.
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        assert revoke_share_link(db_session, link_id=issued.id, tenant_id=uuid.uuid4()) is False

    def test_verify_oversized_input_raises(self, db_session: Session) -> None:
        # Defense against amplification: 1KB+ input rejected
        # before the SHA-256 cost.
        with pytest.raises(ShareRedeemError):
            verify_share_link(db_session, plaintext="exsh_" + ("a" * 1000))
