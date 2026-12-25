"""Recapture every app thumbnail as the app alone.

App captures were taken on the app's editor page, so each one shows Lodge's
sidebar and tabs around the app. The snapshotter now photographs an app on its
run page, cropped to the app. Marking each app capture as taken before any edit
puts it back in the pending feed (which lists a capture older than its
workspace's ``updated_at``); the old image keeps being served until the new one
replaces it, so no card goes blank meanwhile.

Revision ID: 0965_recapture_app_thumbnails
Revises: 0964_domain_landing_apps_page
"""

from alembic import op

revision = "0965_recapture_app_thumbnails"
down_revision = "0964_domain_landing_apps_page"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE workspace_thumbnails
        SET source_updated_at = TIMESTAMPTZ '1970-01-01 00:00:00+00'
        WHERE workspace_kind = 'app'
    """)


def downgrade() -> None:
    # Each recapture records its workspace's real edit time; a capture still
    # waiting keeps the marker, which only makes it pending. Nothing to restore.
    pass
