"""Make organization-only the default audience of a hosted app.

A hosted app with no access policy row used to be served to anyone with its
link. The default is now members of the app's organization signed in to Lodge,
and an anonymous link is always an explicit choice.

Apps already published without a policy row were reachable anonymously, and
people may hold those links. Each one gets an explicit ``link`` policy so its
link keeps working exactly as before; the owner can narrow it from the publish
dialog. Revoked publications are included, so republishing one keeps the
audience it had.

The column default moves to ``organization`` as well, so no insert that omits
the mode can open an app to anonymous readers. From this revision on, publishing
records the organization default as an explicit row, so code from before it
(during the rolling deploy, or after a rollback) never reads a published app's
missing row as anonymous. Each step runs under the migration lock timeout and
retries, rather than holding readers of the table behind a long lock wait.

Revision ID: 0916_hosted_app_org_default
Revises: 0915_app_template_screenshots
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0916_hosted_app_org_default"
down_revision = "0915_app_template_screenshots"
branch_labels = None
depends_on = None


#: Pin every published app without a policy to the audience it was served to.
#: A policy written concurrently by a publish wins: it is the owner's choice.
PIN_PUBLISHED_LINKS = """
    INSERT INTO public_app_access_policies
        (id, tenant_id, project_id, app_workspace_id, mode, created_at, updated_at)
    SELECT gen_random_uuid(), w.tenant_id, w.project_id, w.id, 'link', now(), now()
    FROM app_workspaces w
    WHERE EXISTS (
            SELECT 1 FROM public_app_publications p WHERE p.app_workspace_id = w.id
        )
      AND NOT EXISTS (
            SELECT 1 FROM public_app_access_policies a WHERE a.app_workspace_id = w.id
        )
    ON CONFLICT ON CONSTRAINT uq_public_app_access_policies_workspace DO NOTHING
"""
ORGANIZATION_DEFAULT = (
    "ALTER TABLE public_app_access_policies ALTER COLUMN mode SET DEFAULT 'organization'"
)
#: Before this revision a missing row meant anyone with the link, so a published
#: app left without one (published before its row was written) is pinned to its
#: organization when the older code takes over.
PIN_PUBLISHED_ORGANIZATION = """
    INSERT INTO public_app_access_policies
        (id, tenant_id, project_id, app_workspace_id, mode, created_at, updated_at)
    SELECT gen_random_uuid(), w.tenant_id, w.project_id, w.id, 'organization', now(), now()
    FROM app_workspaces w
    WHERE w.tenant_id IS NOT NULL
      AND EXISTS (
            SELECT 1 FROM public_app_publications p WHERE p.app_workspace_id = w.id
        )
      AND NOT EXISTS (
            SELECT 1 FROM public_app_access_policies a WHERE a.app_workspace_id = w.id
        )
    ON CONFLICT ON CONSTRAINT uq_public_app_access_policies_workspace DO NOTHING
"""
LINK_DEFAULT = "ALTER TABLE public_app_access_policies ALTER COLUMN mode SET DEFAULT 'link'"


def upgrade() -> None:
    execute_with_lock_retries(op, [PIN_PUBLISHED_LINKS, ORGANIZATION_DEFAULT])


def downgrade() -> None:
    execute_with_lock_retries(op, [PIN_PUBLISHED_ORGANIZATION, LINK_DEFAULT])
