"""Record which provider account each connected login signs in as.

A login's credentials belong to one account at the provider (a Google email,
a Microsoft user, a Slack member). Lodge did not store which, so a reconnect
that came back as a different account silently replaced the credentials, and
the connection page named the Lodge member who connected the login instead.

``provider_subject`` is the provider's stable id for that account,
``provider_login`` how people know it (usually an email), and
``previous_provider_login`` the account the login used before its owner last
switched it to a different one, so a sync that can no longer see what it read
can say which account last read it. Connections that hold their own key get
the same three columns. Existing logins start empty and fill in from the
provider on their next sync or sign-in.

Revision ID: 0966_login_provider_identity
Revises: 0965_recapture_app_thumbnails
"""

import sqlalchemy as sa
from alembic import op

revision = "0966_login_provider_identity"
down_revision = "0965_recapture_app_thumbnails"
branch_labels = None
depends_on = None

_COLUMNS = ("provider_subject", "provider_login", "previous_provider_login")


#: Logins, and connections that hold their own key.
_TABLES = ("connector_accounts", "connector_configs")


def upgrade() -> None:
    for table in _TABLES:
        for name in _COLUMNS:
            op.add_column(table, sa.Column(name, sa.Text(), nullable=True))


def downgrade() -> None:
    for table in _TABLES:
        for name in reversed(_COLUMNS):
            op.drop_column(table, name)
