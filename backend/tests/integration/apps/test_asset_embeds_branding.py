"""Integration tests for read-only embed tokens."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.integration.apps.asset_embeds_helpers import *  # noqa: F403


class TestEmbeddableKindsAllowlist:
    def test_only_published_dataset_today(self) -> None:
        # Only published_dataset is embeddable today. Future kinds
        # ship case-by-case after per-kind safety review. This
        # test pins the invariant so a future maintainer adding
        # a kind to the set must also update + justify here.
        assert EMBEDDABLE_KINDS == frozenset({"published_dataset"})


class TestEmbedBrandingAndLocale:
    """The embed-redeem payload carries the asset's tenant
    branding (display name, logo, primary/accent colors, default
    locale) so the public landing page renders in the customer's
    brand without a follow-up authenticated request. Locale flows
    into <html lang> + date/number formatting on the page.

    Internal-only branding fields (support_email, logo_content_type,
    admin notes) MUST NEVER appear in the public payload.
    """

    def test_unauth_redeem_includes_tenant_branding(
        self, db_session: Session, project: Project
    ) -> None:
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.branding import BrandingSettings, set_branding

        tenant = Tenant(
            id=uuid.uuid4(),
            name="Acme Research",
            display_name="Acme Research Group",
            slug="acme",
        )
        db_session.add(tenant)
        db_session.flush()
        set_branding(
            db_session,
            tenant_id=tenant.id,
            branding=BrandingSettings(
                display_name="Acme Research Group",
                logo_url="https://cdn.example/acme.svg",
                primary_color="#0f172a",
                accent_color="#0ea5e9",
                default_locale="fr",
                default_theme="dark",
                support_email="ops@acme.example",
            ),
        )
        # Bind the project (and therefore the publication) to this
        # branded tenant so the resolver finds it.
        project.tenant_id = tenant.id
        db_session.add(project)
        db_session.flush()
        pub = _seed_publication(db_session, project, label="Branded Pub")
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        res = client.get(f"/api/embeds/{issued.plaintext}")
        assert res.status_code == 200
        body = res.json()
        branding = body["branding"]
        assert branding is not None
        assert branding["display_name"] == "Acme Research Group"
        assert branding["logo_url"] == "https://cdn.example/acme.svg"
        assert branding["primary_color"] == "#0f172a"
        assert branding["accent_color"] == "#0ea5e9"
        assert branding["default_locale"] == "fr"
        assert branding["default_theme"] == "dark"
        # Defence-in-depth: support_email is NOT public-safe and
        # must NOT appear in the embed branding subset even though
        # the tenant has it set.
        assert "support_email" not in branding

    def test_unauth_redeem_includes_default_tenant_branding(
        self, db_session: Session, project: Project
    ) -> None:
        """A tenant's default display name remains available to public embeds."""
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(db_session, asset_kind="published_dataset", asset_id=pub.id)
        db_session.commit()
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(embeds_public_router, prefix="/api")
        client = TestClient(app)
        res = client.get(f"/api/embeds/{issued.plaintext}")
        assert res.status_code == 200
        assert res.json()["branding"]["display_name"] == "Default Tenant"
