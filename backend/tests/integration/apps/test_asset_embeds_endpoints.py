"""Integration tests for read-only embed tokens."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.apps.asset_embeds_helpers import *  # noqa: F403


class TestAdminEmbedEndpoints:
    def test_post_returns_plaintext_once(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        # The project's own tenant: row security hides its publications from
        # any other tenant.
        token = _current_tenant_id.set(project.tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/embeds",
                json={
                    "asset_kind": "published_dataset",
                    "asset_id": str(pub.id),
                    "promotion_label": "Dataset",
                    "promotion_url": "https://github.com/joinlodge/network-data",
                },
            )
            assert res.status_code == 201
            body = res.json()
            assert body["plaintext"].startswith("exemb_")
            assert body["asset_kind"] == "published_dataset"
            assert body["asset_id"] == str(pub.id)
            assert body["content_mode"] == "snapshot"
            assert body["promotion_label"] == "Dataset"
            assert body["promotion_url"] == "https://github.com/joinlodge/network-data"
        finally:
            _current_tenant_id.reset(token)

    def test_post_non_embeddable_kind_422(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/embeds",
                json={
                    "asset_kind": "unsupported_workspace",
                    "asset_id": str(uuid.uuid4()),
                },
            )
            assert res.status_code == 422
        finally:
            _current_tenant_id.reset(token)

    def test_post_missing_asset_422(self, db_session: Session, admin_user: User) -> None:
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/embeds",
                json={
                    "asset_kind": "published_dataset",
                    "asset_id": str(uuid.uuid4()),
                },
            )
            assert res.status_code == 422
        finally:
            _current_tenant_id.reset(token)

    def test_delete_round_trip(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        tenant_id = uuid.uuid4()
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        token = _current_tenant_id.set(tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.delete(f"/api/embeds/{issued.id}")
            assert res.status_code == 204
        finally:
            _current_tenant_id.reset(token)

    def test_delete_cross_tenant_404(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Anti-enumeration: an admin in tenant B who probes a
        # known token id from tenant A gets 404, not 403.
        pub = _seed_publication(db_session, project)
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_a,
        )
        db_session.commit()
        token = _current_tenant_id.set(tenant_b)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.delete(f"/api/embeds/{issued.id}")
            assert res.status_code == 404
        finally:
            _current_tenant_id.reset(token)

    def test_no_tenant_context_400(self, db_session: Session, admin_user: User) -> None:
        token = _current_tenant_id.set(None)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/embeds",
                json={
                    "asset_kind": "published_dataset",
                    "asset_id": str(uuid.uuid4()),
                },
            )
            assert res.status_code == 400
        finally:
            _current_tenant_id.reset(token)


# ---------------------------------------------------------------------------
# Public redeem endpoint
# ---------------------------------------------------------------------------


class TestPublicRedeemEndpoint:
    def test_unauth_redeem_returns_label(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project, label="Public-Render Pub")
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        # NO require_admin override — endpoint is unauth.
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        res = client.get(f"/api/embeds/{issued.plaintext}")
        assert res.status_code == 200
        body = res.json()
        assert body["asset_kind"] == "published_dataset"
        assert body["label"] == "Public-Render Pub"
        # Public-safe payload fields surfaced from PublishedDataset.
        assert body["source_name_at_publish"] == "Embed test workspace"
        assert "description" in body
        assert "citation_metadata" in body

    def test_unauth_redeem_does_not_leak_internal_fields(
        self, db_session: Session, project: Project
    ) -> None:
        # /security regression: the unauth response MUST NOT
        # carry tenant_id / project_id / published_by /
        # visibility — an external visitor with the embed token
        # must not learn which user / project the asset belongs
        # to.
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        res = client.get(f"/api/embeds/{issued.plaintext}")
        body = res.json()
        forbidden = {
            "tenant_id",
            "project_id",
            "published_by",
            "visibility",
            "created_by",
            "token_hash",
            "asset_id",  # internal UUID must not be surfaced (/security)
        }
        assert forbidden.isdisjoint(body.keys()), (
            f"embed response leaks internal field(s): {forbidden & body.keys()}"
        )
        # CORS header must be present so cross-origin iframe fetch succeeds.
        assert res.headers.get("access-control-allow-origin") == "*"

    def test_unknown_token_404(self, db_session: Session) -> None:
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        res = client.get("/api/embeds/exemb_" + ("a" * 48))
        assert res.status_code == 404

    def test_payload_load_failure_404(
        self, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import backend.api.embeds as embeds

        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")

        def unavailable(*_args):
            raise ValueError("Private payload loading failure")

        monkeypatch.setattr(embeds, "build_embed_payload", unavailable)
        client = TestClient(app, raise_server_exceptions=False)

        response = client.get(f"/api/embeds/{issued.plaintext}")

        assert response.status_code == 404
        assert response.json() == {"detail": "embed not found"}

    def test_expired_token_404(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=1),
        )
        db_session.commit()
        # Backdate via direct SQL bypass.
        row = db_session.get(AssetEmbedToken, issued.id)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.add(row)
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        res = client.get(f"/api/embeds/{issued.plaintext}")
        assert res.status_code == 404

    def test_revoked_token_404(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        revoke_embed_token(db_session, token_id=issued.id, tenant_id=None)
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        res = client.get(f"/api/embeds/{issued.plaintext}")
        assert res.status_code == 404

    def test_view_cap_404(self, db_session: Session, project: Project) -> None:
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            max_views=1,
        )
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        # First call OK
        assert client.get(f"/api/embeds/{issued.plaintext}").status_code == 200
        # Second hits the cap.
        assert client.get(f"/api/embeds/{issued.plaintext}").status_code == 404

    def test_oversized_token_404(self, db_session: Session) -> None:
        # Defense against amplification: a 10MB Authorization-
        # style payload gets rejected before the SHA-256 cost.
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        # Length cap is 256; 1024 chars must reject.
        res = client.get("/api/embeds/" + ("x" * 1024))
        # Could be 404 (handler) or 414 (URL too long depending on
        # framework) — but never 500.
        assert res.status_code in (404, 414, 422)


class TestEmbedIssuerMustReadTheAsset:
    def test_integration_grant_without_project_access_cannot_publish(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An embed publishes the asset; the grant alone must not reach it."""
        import backend.core.authz.tenant_capabilities as tenant_capabilities
        from backend.api.auth import get_current_user

        pub = _seed_publication(db_session, project)
        monkeypatch.setattr(
            tenant_capabilities,
            "caller_tenant_capabilities",
            lambda user, tenant_id=None: frozenset({"tenant.integration.manage"}),
        )
        token = _current_tenant_id.set(project.tenant_id)
        try:
            _bind_session(db_session)
            app = _make_app(normal_user)
            app.dependency_overrides[get_current_user] = lambda: AuthUser(
                user_id=str(normal_user.id),
                email=normal_user.email,
                display_name=normal_user.email,
                is_admin=False,
                principal_kind="user",
                tenant_id=project.tenant_id,
            )
            res = TestClient(app).post(
                "/api/embeds",
                json={"asset_kind": "published_dataset", "asset_id": str(pub.id)},
            )
            assert res.status_code == 404, res.text
        finally:
            _current_tenant_id.reset(token)
