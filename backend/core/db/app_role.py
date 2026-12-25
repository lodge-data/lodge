"""Provision the non-owner runtime role that row-level security applies to.

Lodge's tables are owned by the role migrations run as. Postgres exempts a
table's owner from row-level security on tables that do not force it, and
superusers from every policy, so enforcement needs the application to connect
as a different role. That role gets data privileges only: it can read and
write rows, use sequences, and call functions, but it owns nothing, so it can
neither alter the schema nor escape a policy.

``provision_app_role`` is idempotent and must run as the table owner. It
grants on every schema the owner owns (``public`` plus schemas such as
``iceberg_catalog``) and sets default privileges, so tables, sequences, and
functions created by later migrations are granted automatically.
"""

from __future__ import annotations

from psycopg2 import sql as psycopg_sql
from psycopg2.extensions import encrypt_password
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from backend.core.db.auth_assertions import provision_auth_assertion_key
from backend.core.security.sql_safety import quote_ident, validate_identifier

DEFAULT_APP_ROLE = "lodge_app"
PRIVATE_SCHEMAS = frozenset({"lodge_private"})

# Row privileges only. TRUNCATE is deliberately absent: it is not subject to
# row-level security, so granting it would let the runtime empty every
# tenant's rows in one statement.
_PRIVILEGES_BY_KIND = (
    ("TABLES", "SELECT, INSERT, UPDATE, DELETE"),
    ("SEQUENCES", "USAGE, SELECT, UPDATE"),
    ("FUNCTIONS", "EXECUTE"),
)
_ROLE_RESTRICTIONS = "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"


def _owned_schemas(connection: Connection) -> list[str]:
    """Schemas holding objects the owner owns, or owned by the owner.

    On Postgres 15+ ``public`` belongs to ``pg_database_owner`` rather than
    the migration role, so schema ownership alone would skip the schema that
    holds nearly every table. What matters for granting is which objects the
    owner owns.
    """
    schemas = list(
        connection.execute(
            text(
                "SELECT n.nspname FROM pg_namespace n "
                "WHERE n.nspname NOT LIKE 'pg\\_%' AND n.nspname <> 'information_schema' "
                "AND (n.nspowner = current_user::regrole OR EXISTS ("
                "  SELECT 1 FROM pg_class c WHERE c.relnamespace = n.oid "
                "  AND c.relowner = current_user::regrole) OR EXISTS ("
                "  SELECT 1 FROM pg_proc p WHERE p.pronamespace = n.oid "
                "  AND p.proowner = current_user::regrole)) "
                "ORDER BY n.nspname"
            )
        ).scalars()
    )
    return [schema for schema in schemas if schema not in PRIVATE_SCHEMAS]


def _ensure_role(connection: Connection, role: str, password: str | None) -> None:
    existing = connection.execute(
        text(
            "SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls "
            "FROM pg_roles WHERE rolname=:role"
        ),
        {"role": role},
    ).first()
    # Role rows are shared by every database in a Postgres cluster. Rewriting
    # an already restricted role makes independent workspace setup collide.
    if existing is not None and password is None and not any(existing):
        return
    quoted = quote_ident(role)
    if existing is None:
        login = "LOGIN" if password is not None else "NOLOGIN"
        connection.execute(text(f"CREATE ROLE {quoted} WITH {login} {_ROLE_RESTRICTIONS}"))
    elif password is not None:
        connection.execute(text(f"ALTER ROLE {quoted} WITH LOGIN {_ROLE_RESTRICTIONS}"))
    else:
        # Re-provisioning without a password must never disable the login of a
        # role a deployment already connects with; only re-assert restrictions.
        connection.execute(text(f"ALTER ROLE {quoted} WITH {_ROLE_RESTRICTIONS}"))
    if password is not None:
        # ALTER ROLE cannot bind its password, and a statement log would record
        # a plaintext literal, so libpq hashes it here and only the SCRAM
        # verifier crosses the wire.
        # psycopg2 composes the statement: the verifier's colons would read
        # as bind parameters to SQLAlchemy's text().
        raw = connection.connection.dbapi_connection
        if raw is None:
            raise RuntimeError("role provisioning lost its database connection")
        verifier = encrypt_password(password, role, raw, "scram-sha-256")
        cursor = raw.cursor()
        try:
            cursor.execute(
                psycopg_sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(
                    psycopg_sql.Identifier(role), psycopg_sql.Literal(verifier)
                )
            )
        finally:
            cursor.close()


def grant_schema_privileges(connection: Connection, schema: str, role: str) -> None:
    """Grant ``role`` the runtime's row privileges on ``schema``, now and for later objects.

    Must run as the owner of the schema's objects. Callers that create a schema
    after provisioning (the Iceberg catalog bootstrap) use this so the runtime
    role is not locked out of it.
    """
    if schema in PRIVATE_SCHEMAS:
        raise ValueError("runtime privileges cannot be granted on a private system schema")
    validate_identifier(role, "role name")
    quoted_role = quote_ident(role)
    quoted_schema = quote_ident(schema)
    connection.execute(text(f"GRANT USAGE ON SCHEMA {quoted_schema} TO {quoted_role}"))
    for kind, privileges in _PRIVILEGES_BY_KIND:
        connection.execute(
            text(f"GRANT {privileges} ON ALL {kind} IN SCHEMA {quoted_schema} TO {quoted_role}")
        )
        connection.execute(
            text(
                f"ALTER DEFAULT PRIVILEGES IN SCHEMA {quoted_schema} "
                f"GRANT {privileges} ON {kind} TO {quoted_role}"
            )
        )


def _deny_private_schema_privileges(connection: Connection, role: str) -> None:
    quoted_role = quote_ident(role)
    for schema in PRIVATE_SCHEMAS:
        if not connection.scalar(text("SELECT to_regnamespace(:schema)"), {"schema": schema}):
            continue
        quoted_schema = quote_ident(schema)
        connection.execute(text(f"REVOKE ALL ON SCHEMA {quoted_schema} FROM {quoted_role}, PUBLIC"))
        for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
            connection.execute(
                text(
                    f"REVOKE ALL ON ALL {kind} IN SCHEMA {quoted_schema} FROM {quoted_role}, PUBLIC"
                )
            )
            connection.execute(
                text(
                    f"ALTER DEFAULT PRIVILEGES IN SCHEMA {quoted_schema} "
                    f"REVOKE ALL ON {kind} FROM {quoted_role}, PUBLIC"
                )
            )


def provision_app_role(
    engine: Engine,
    role: str = DEFAULT_APP_ROLE,
    password: str | None = None,
    *,
    role_admin_engine: Engine | None = None,
) -> list[str]:
    """Create or update ``role`` and grant it data privileges; return the schemas granted.

    ``password=None`` creates a NOLOGIN role, reachable only through
    ``SET ROLE`` by a member (the test harness uses this), and leaves an
    existing role's login untouched. ``engine`` must be the table owner, the
    role migrations use: only an owner can grant on its objects.

    Creating or altering a role needs ``CREATEROLE``, which the owner often
    lacks on managed Postgres (Azure Flexible Server keeps it on the server
    admin). ``role_admin_engine`` names that admin; it manages the role only
    and never receives table grants. Without it the owner does both.
    """
    validate_identifier(role, "role name")
    quoted_role = quote_ident(role)
    if role_admin_engine is not None:
        with role_admin_engine.begin() as admin:
            _ensure_role(admin, role, password)
    with engine.begin() as connection:
        if role_admin_engine is None:
            _ensure_role(connection, role, password)
        provision_auth_assertion_key(connection)
        _deny_private_schema_privileges(connection, role)
        database = connection.execute(text("SELECT current_database()")).scalar_one()
        connection.execute(
            text(f"GRANT CONNECT, TEMPORARY ON DATABASE {quote_ident(database)} TO {quoted_role}")
        )
        schemas = _owned_schemas(connection)
        for schema in schemas:
            grant_schema_privileges(connection, schema, role)
    return schemas
