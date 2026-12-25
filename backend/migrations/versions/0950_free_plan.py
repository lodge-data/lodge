"""The permanent Free plan replaces the card trial.

``free`` becomes a valid ``tenants.plan`` and ``self_serve_signups.plan``.
Resource policies stop carrying the trial flag: the Free plan marks its hard
allowances with ``free`` instead, and a policy that still names ``trial`` no
longer validates, so the key is removed from every stored policy (tenant
settings and the two deployment-wide policy settings).

Revision ID: 0950_free_plan
Revises: 0949_signup_recovery
"""

from alembic import op

revision = "0950_free_plan"
down_revision = "0949_signup_recovery"
branch_labels = None
depends_on = None

_POLICY_SETTINGS = "('deployment_resource_limits', 'default_tenant_resource_limits')"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "ALTER TABLE tenants DROP CONSTRAINT ck_tenant_plan, "
        "ADD CONSTRAINT ck_tenant_plan CHECK (plan IN ('free', 'starter', 'growth', 'enterprise'))"
    )
    op.execute(
        "ALTER TABLE self_serve_signups DROP CONSTRAINT ck_self_serve_signups_plan, "
        "ADD CONSTRAINT ck_self_serve_signups_plan "
        "CHECK (plan IS NULL OR plan IN ('free', 'starter', 'growth'))"
    )
    op.execute(
        """UPDATE tenants
        SET settings_json = jsonb_set(settings_json, '{resources}',
            (settings_json -> 'resources') - 'trial')
        WHERE jsonb_typeof(settings_json -> 'resources') = 'object'
          AND (settings_json -> 'resources') ? 'trial'"""
    )
    op.execute(
        f"""UPDATE system_settings SET value = value - 'trial'
        WHERE key IN {_POLICY_SETTINGS}
          AND jsonb_typeof(value) = 'object' AND value ? 'trial'"""
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """UPDATE tenants
        SET settings_json = jsonb_set(settings_json, '{resources}',
            (settings_json -> 'resources') - 'free')
        WHERE jsonb_typeof(settings_json -> 'resources') = 'object'
          AND (settings_json -> 'resources') ? 'free'"""
    )
    op.execute(
        f"""UPDATE system_settings SET value = value - 'free'
        WHERE key IN {_POLICY_SETTINGS}
          AND jsonb_typeof(value) = 'object' AND value ? 'free'"""
    )
    op.execute(
        "ALTER TABLE self_serve_signups DROP CONSTRAINT ck_self_serve_signups_plan, "
        "ADD CONSTRAINT ck_self_serve_signups_plan "
        "CHECK (plan IS NULL OR plan IN ('starter', 'growth'))"
    )
    op.execute(
        "ALTER TABLE tenants DROP CONSTRAINT ck_tenant_plan, "
        "ADD CONSTRAINT ck_tenant_plan CHECK (plan IN ('starter', 'growth', 'enterprise'))"
    )
