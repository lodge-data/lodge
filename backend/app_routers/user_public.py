"""Upload, user preferences, public sharing, bookmarks, and job routers."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.apps_directory import router as apps_directory_router
from backend.api.billing import router as billing_router
from backend.api.bookmarks import asset_router as bookmarks_asset_router
from backend.api.bookmarks import user_router as bookmarks_user_router
from backend.api.documents.upload import router as upload_router
from backend.api.embeds import admin_router as embeds_admin_router
from backend.api.embeds import public_router as embeds_public_router
from backend.api.jobs import router as jobs_router
from backend.api.marketplace.microsoft import router as microsoft_marketplace_router
from backend.api.organization_deletion import router as organization_deletion_router
from backend.api.platform.branding import router as branding_router
from backend.api.platform.i18n import router as i18n_router
from backend.api.public_apps import public_router as public_apps_router
from backend.api.public_apps import publishing_router as public_app_publishing_router
from backend.api.public_list_match import router as public_list_match_router
from backend.api.self_serve import router as self_serve_router
from backend.api.self_serve_agent_signup import router as self_serve_agent_signup_router
from backend.api.share_links import admin_router as share_links_admin_router
from backend.api.share_links import public_router as share_links_public_router
from backend.api.user.email_identity import router as user_email_identity_router
from backend.api.user.email_sender import router as user_email_sender_router
from backend.api.user.locale import router as user_locale_router
from backend.api.user.notification_preferences import router as user_notification_preferences_router
from backend.api.user.theme import router as user_theme_router
from backend.api.user.tour import router as user_tour_router


def routers() -> tuple[APIRouter, ...]:
    return (
        self_serve_router,
        self_serve_agent_signup_router,
        billing_router,
        organization_deletion_router,
        microsoft_marketplace_router,
        upload_router,
        user_email_identity_router,
        user_email_sender_router,
        user_locale_router,
        user_notification_preferences_router,
        user_theme_router,
        user_tour_router,
        branding_router,
        i18n_router,
        embeds_admin_router,
        embeds_public_router,
        public_apps_router,
        public_app_publishing_router,
        apps_directory_router,
        public_list_match_router,
        share_links_admin_router,
        share_links_public_router,
        bookmarks_user_router,
        bookmarks_asset_router,
        jobs_router,
    )
