"""Separate account identity from organization access."""

from alembic import op

from backend.core.db.tenant_policies import TenantTable, install_statements

revision = "0968_tenant_memberships"
down_revision = "0967_fast_grant_input_guard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE tenant_memberships (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            is_active boolean NOT NULL DEFAULT true,
            created_at timestamp NOT NULL DEFAULT now(),
            updated_at timestamp NOT NULL DEFAULT now(),
            CONSTRAINT uq_tenant_membership UNIQUE(user_id, tenant_id)
        )
    """)
    op.create_index("ix_tenant_memberships_tenant_id", "tenant_memberships", ["tenant_id"])
    op.execute("""
        INSERT INTO tenant_memberships(user_id, tenant_id)
        SELECT id, tenant_id FROM users WHERE tenant_id IS NOT NULL
    """)

    for statement in install_statements(TenantTable("tenant_memberships", False)):
        op.execute(statement)

    # Cover bulk provisioning and older app processes during rolling upgrades.
    op.execute("""
        CREATE FUNCTION lodge_bind_primary_membership() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS NOT DISTINCT FROM OLD.tenant_id THEN RETURN NEW; END IF;
            DELETE FROM tenant_memberships WHERE user_id=NEW.id AND tenant_id=OLD.tenant_id;
          END IF;
          IF NEW.tenant_id IS NOT NULL THEN
            INSERT INTO tenant_memberships(user_id, tenant_id) VALUES(NEW.id, NEW.tenant_id)
              ON CONFLICT (user_id, tenant_id) DO NOTHING;
          END IF;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER bind_primary_membership AFTER INSERT OR UPDATE OF tenant_id ON users
        FOR EACH ROW EXECUTE FUNCTION lodge_bind_primary_membership()
    """)

    _update_checks(reverse=False)


def downgrade() -> None:
    _update_checks(reverse=True)
    op.execute("DROP TRIGGER bind_primary_membership ON users")
    op.execute("DROP FUNCTION lodge_bind_primary_membership()")
    op.drop_table("tenant_memberships")


def _update_checks(*, reverse: bool) -> None:
    """Preserve the deployed function bodies and privileges outside these predicates."""
    import sqlalchemy as sa

    connection = op.get_bind()

    def patch(name: str, *pairs: tuple[str, str]) -> None:
        schema, function = name.split(".")
        sql = connection.execute(
            sa.text("""
            SELECT pg_get_functiondef(p.oid) FROM pg_proc p
            JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname=:schema AND p.proname=:function
        """),
            {"schema": schema, "function": function},
        ).scalar_one()
        for old, new in pairs:
            if reverse:
                old, new = new, old
            if old not in sql:
                raise RuntimeError(f"Unexpected authorization predicate in {name}")
            sql = sql.replace(old, new)
        connection.exec_driver_sql(sql, execution_options={"no_parameters": True})

    def member(target: str, actor: str = "u.id") -> str:
        return (
            "EXISTS (SELECT 1 FROM public.tenant_memberships tm "
            f"WHERE tm.user_id={actor} AND tm.tenant_id={target} AND tm.is_active)"
        )

    def same(target: str) -> str:
        return f"((u.tenant_id IS NULL AND {target} IS NULL) OR {member(target)})"

    def admitted(target: str) -> str:
        return f"({same(target)} OR (u.is_admin AND u.tenant_id IS NULL))"

    patch(
        "public.lodge_operate_marking",
        (
            "person.tenant_id IS DISTINCT FROM tenant",
            f"NOT ((person.tenant_id IS NULL AND tenant IS NULL) OR {member('tenant', 'actor')})",
        ),
    )
    patch(
        "lodge_private.tenant_capability_held",
        (
            "p_tenant IS NOT NULL AND person.tenant_id IS NOT NULL\n"
            "           AND person.tenant_id IS DISTINCT FROM p_tenant",
            "p_tenant IS NOT NULL AND NOT (person.tenant_id IS NULL AND person.is_admin) "
            f"AND NOT {member('p_tenant', 'p_actor')}",
        ),
        (
            "IF person.is_admin THEN",
            "IF person.is_admin AND (person.tenant_id IS NULL OR person.tenant_id=p_tenant) THEN",
        ),
    )
    for name, target in [
        ("public.lodge_access_admin_write_allowed", "r.tenant_id"),
        ("public.lodge_notification_asset_visible", "p.tenant_id"),
        ("public.lodge_model_snapshot_command", "tenant"),
        ("lodge_private.network_analysis_actor_current", "tenant"),
        ("lodge_private.project_table_cleanup_job", "job.tenant_id"),
        ("lodge_private.register_access_authorization", "project_tenant"),
        ("lodge_private.transfer_principal_current", "p.tenant_id"),
    ]:
        patch(
            name, (f"(u.tenant_id IS NOT DISTINCT FROM {target} OR u.is_admin)", admitted(target))
        )
    access = (
        "(u.is_admin OR u.tenant_id IS NOT DISTINCT FROM p.tenant_id)",
        admitted("p.tenant_id"),
    )
    patch("public.lodge_library_shared_with_me", access)
    for name in ["lodge_private.key_action_authorized", "public.lodge_access_input_purposes"]:
        patch(
            name,
            access,
            (
                "SELECT u.id,u.is_admin,p.tenant_id",
                "SELECT u.id,(u.is_admin AND (u.tenant_id IS NULL OR "
                "u.tenant_id=p.tenant_id)) AS is_admin,p.tenant_id",
            ),
        )
    for name, target in [
        ("sharing_principal_current", "tenant"),
        ("marking_holder_valid", "p.tenant_id"),
        ("read_marking_operator", "p.tenant_id"),
        ("marking_operator_principals", "tenant"),
        ("marking_configuration_allowed", "p_tenant"),
    ]:
        patch("lodge_private." + name, (f"u.tenant_id IS NOT DISTINCT FROM {target}", same(target)))
