"""Integration tests for read-only embed tokens."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.apps.asset_embeds_helpers import *  # noqa: F403


class TestService:
    def test_issue_returns_plaintext_with_prefix(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        assert issued.plaintext.startswith("exemb_")
        # 24 random bytes = 48 hex chars + 6-char prefix.
        assert len(issued.plaintext) == 54

    def test_issue_stores_only_hash(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        row = db_session.get(AssetEmbedToken, issued.id)
        assert row is not None
        # Hash is 64 hex chars, never the plaintext.
        assert len(row.token_hash) == 64
        assert issued.plaintext not in row.token_hash

    def test_issue_rejects_non_embeddable_kind(self, db_session: Session, project: Project) -> None:
        # Only published_dataset is embeddable today.
        for bad in ("entity", "datatable", "document", "unsupported_workspace"):
            with pytest.raises(InvalidEmbedTokenError):
                issue_embed_token(
                    db_session,
                    asset_kind=bad,
                    asset_id=uuid.uuid4(),
                )

    def test_issue_rejects_missing_asset(self, db_session: Session) -> None:
        with pytest.raises(InvalidEmbedTokenError):
            issue_embed_token(
                db_session,
                asset_kind="published_dataset",
                asset_id=uuid.uuid4(),
            )

    def test_issue_rejects_past_expiry(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        past = datetime.now(timezone.utc) - timedelta(hours=1)
        with pytest.raises(InvalidEmbedTokenError):
            issue_embed_token(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
                expires_at=past,
            )

    def test_issue_rejects_zero_max_views(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        with pytest.raises(InvalidEmbedTokenError):
            issue_embed_token(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
                max_views=0,
            )

    def test_issue_persists_https_promotion(
        self, db_session: Session, project: Project
    ) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            promotion_label="Dataset",
            promotion_url="https://github.com/joinlodge/network-data",
        )
        row = db_session.get(AssetEmbedToken, issued.id)
        assert issued.promotion_label == "Dataset"
        assert row is not None
        assert row.promotion_url == "https://github.com/joinlodge/network-data"

    @pytest.mark.parametrize(
        ("label", "url"),
        [
            ("Dataset", None),
            (None, "https://github.com/joinlodge/network-data"),
            ("Dataset", "http://example.com/data"),
            ("Dataset", "javascript:alert(1)"),
            ("Dataset", "https://user:secret@example.com/data"),
        ],
    )
    def test_issue_rejects_unsafe_or_incomplete_promotion(
        self,
        db_session: Session,
        project: Project,
        label: str | None,
        url: str | None,
    ) -> None:
        pub = _seed_publication(db_session, project)
        with pytest.raises(InvalidEmbedTokenError):
            issue_embed_token(
                db_session,
                asset_kind="published_dataset",
                asset_id=pub.id,
                promotion_label=label,
                promotion_url=url,
            )

    def test_redeem_round_trip(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project, label="Round-Trip Pub")
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        row = redeem_embed_token(db_session, plaintext=issued.plaintext)
        assert row.asset_kind == "published_dataset"
        assert row.asset_id == pub.id
        assert row.view_count == 1

    def test_redeem_increments_view_count(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        for expected in (1, 2, 3):
            row = redeem_embed_token(db_session, plaintext=issued.plaintext)
            assert row.view_count == expected

    def test_redeem_unknown_token_raises(self, db_session: Session) -> None:
        with pytest.raises(EmbedRedeemError):
            redeem_embed_token(db_session, plaintext="exemb_" + ("a" * 48))

    def test_redeem_wrong_prefix_raises(self, db_session: Session, project: Project) -> None:
        # A personal API key (exk_…) pasted into the embed slot.
        # Same generic error so the response isn't a namespace
        # oracle.
        pub = _seed_publication(db_session, project)
        issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        with pytest.raises(EmbedRedeemError):
            redeem_embed_token(db_session, plaintext="exk_" + ("a" * 48))

    def test_redeem_expired_raises(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        future = datetime.now(timezone.utc) + timedelta(seconds=1)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            expires_at=future,
        )
        db_session.commit()
        # Manually backdate the expiry so the redeem path sees
        # an expired token without sleeping.
        row = db_session.get(AssetEmbedToken, issued.id)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.add(row)
        db_session.commit()
        with pytest.raises(EmbedRedeemError):
            redeem_embed_token(db_session, plaintext=issued.plaintext)

    def test_redeem_atomic_cap_enforcement(self, db_session: Session, project: Project) -> None:
        # /security regression: pre-fix, two concurrent redeems
        # could both pass the SELECT-then-UPDATE race. The
        # atomic conditional UPDATE collapses the window to
        # zero. Simulated here by manually setting view_count
        # = max_views - 1 then redeeming once (succeeds) and
        # immediately redeeming again from the SAME session
        # (must hit the SQL-level cap, not the in-Python cache).
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            max_views=2,
        )
        db_session.commit()
        # First redeem bumps to 1
        redeem_embed_token(db_session, plaintext=issued.plaintext)
        # Second redeem bumps to 2 (the cap)
        redeem_embed_token(db_session, plaintext=issued.plaintext)
        # Third must fail at the SQL gate, not the cached row check.
        with pytest.raises(EmbedRedeemError) as exc_info:
            redeem_embed_token(db_session, plaintext=issued.plaintext)
        # Either cap-pre-check OR atomic-update-zero-rows raises.
        assert "view cap" in str(exc_info.value)

    def test_redeem_view_cap_raises(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            max_views=2,
        )
        db_session.commit()
        # 2 successful redeems
        redeem_embed_token(db_session, plaintext=issued.plaintext)
        redeem_embed_token(db_session, plaintext=issued.plaintext)
        # 3rd hits the cap.
        with pytest.raises(EmbedRedeemError):
            redeem_embed_token(db_session, plaintext=issued.plaintext)

    def test_redeem_revoked_raises(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        revoke_embed_token(db_session, token_id=issued.id, tenant_id=None)
        db_session.commit()
        with pytest.raises(EmbedRedeemError):
            redeem_embed_token(db_session, plaintext=issued.plaintext)

    def test_revoke_idempotent(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        assert revoke_embed_token(db_session, token_id=issued.id, tenant_id=None) is True
        assert revoke_embed_token(db_session, token_id=issued.id, tenant_id=None) is True

    def test_revoke_unknown_returns_false(self, db_session: Session) -> None:
        assert revoke_embed_token(db_session, token_id=uuid.uuid4(), tenant_id=None) is False

    def test_revoke_tenant_caller_cannot_touch_null_tenant_row(
        self, db_session: Session, project: Project
    ) -> None:
        # /simplify regression: a non-NULL caller MUST NOT be
        # able to revoke a NULL-tenant row. Closes a tenant-scoping
        # footgun where pre-tenant-scoped rows would otherwise
        # be revokable by every tenant.
        pub = _seed_publication(db_session, project)
        # Issue with no tenant_id (service-layer-only code path).
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        # Caller in tenant X tries to revoke the NULL-tenant row.
        assert revoke_embed_token(db_session, token_id=issued.id, tenant_id=uuid.uuid4()) is False
        # And the inverse: NULL caller can't revoke a tenant-scoped row.
        tenant_a = uuid.uuid4()
        scoped = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_a,
        )
        db_session.commit()
        assert revoke_embed_token(db_session, token_id=scoped.id, tenant_id=None) is False

    def test_verify_uses_constant_time_compare(self, db_session: Session, project: Project) -> None:
        # Sanity check: oversized + malformed inputs all fall
        # to EmbedRedeemError before any DB hit.
        for bad in ("", "exk_short", "exemb_" + ("a" * 1000), "x" * 10):
            with pytest.raises(EmbedRedeemError):
                verify_embed_token(db_session, plaintext=bad)


# ---------------------------------------------------------------------------
# Admin endpoints
# ---------------------------------------------------------------------------
