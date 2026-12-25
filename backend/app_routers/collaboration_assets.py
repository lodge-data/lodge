"""Webhook, project, group, activity, asset, comment, citation, and notification routers."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.access.linked_records import router as access_linked_records_router
from backend.api.access.report import router as access_report_router
from backend.api.access.requests import router as access_requests_router
from backend.api.activity import asset_router as asset_activity_router
from backend.api.activity import router as activity_router
from backend.api.api_keys import router as api_keys_router
from backend.api.asset_comments import asset_router as asset_comments_asset_router
from backend.api.asset_comments import comment_router as asset_comments_comment_router
from backend.api.asset_comments import (
    project_mentionable_router as asset_comments_mentionable_router,
)
from backend.api.asset_lineage import corrections_router as citation_corrections_router
from backend.api.asset_lineage import router as asset_lineage_router
from backend.api.assets.archive import router as asset_archive_router
from backend.api.assets.avatars import router as asset_avatars_router
from backend.api.assets.collections import project_router as project_collections_router
from backend.api.assets.custom_fields import admin_router as asset_custom_fields_admin_router
from backend.api.assets.custom_fields import project_router as asset_custom_fields_project_router
from backend.api.assets.metadata import router as asset_metadata_router
from backend.api.assets.permissions import router as asset_permissions_router
from backend.api.assets.pins import project_router as project_pins_router
from backend.api.assets.presence import router as presence_router
from backend.api.assets.quality import router as asset_quality_router
from backend.api.assets.sharing import router as asset_sharing_router
from backend.api.assets.terms import router as asset_terms_router
from backend.api.citations import router as citations_router
from backend.api.glossary import router as glossary_router
from backend.api.groups import router as groups_router
from backend.api.library import routers as library_routers
from backend.api.notes import router as notes_router
from backend.api.notifications import router as notifications_router
from backend.api.notifications.admin_user import router as admin_user_notifications_router
from backend.api.notifications.subscriptions import router as notification_subscriptions_router
from backend.api.pipelines import router as pipelines_router
from backend.api.projects import router as projects_router
from backend.api.projects.input_requests import router as project_input_requests_router
from backend.api.projects.members import router as project_members_router
from backend.api.projects.setup import router as project_setup_router
from backend.api.projects.workspace import router as project_workspace_router
from backend.api.service_accounts import router as service_accounts_router
from backend.api.tags import project_router as project_tags_router
from backend.api.tags import tag_router as tags_router
from backend.api.webhook_subscriptions import retry_router as webhook_retry_router
from backend.api.webhook_subscriptions import router as webhook_subscriptions_router


def routers() -> tuple[APIRouter, ...]:
    return (
        webhook_subscriptions_router,
        webhook_retry_router,
        pipelines_router,
        projects_router,
        project_members_router,
        project_setup_router,
        project_input_requests_router,
        groups_router,
        project_workspace_router,
        *library_routers,
        project_collections_router,
        project_pins_router,
        asset_avatars_router,
        project_tags_router,
        tags_router,
        access_linked_records_router,
        access_report_router,
        access_requests_router,
        activity_router,
        asset_activity_router,
        asset_metadata_router,
        asset_archive_router,
        asset_comments_asset_router,
        asset_comments_comment_router,
        asset_comments_mentionable_router,
        asset_lineage_router,
        citation_corrections_router,
        citations_router,
        asset_permissions_router,
        asset_sharing_router,
        asset_quality_router,
        asset_terms_router,
        glossary_router,
        asset_custom_fields_admin_router,
        asset_custom_fields_project_router,
        notes_router,
        presence_router,
        notifications_router,
        notification_subscriptions_router,
        admin_user_notifications_router,
        api_keys_router,
        service_accounts_router,
    )
