"""Runtime role reprovisioning cannot expose internal policy evaluators."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.core.db.app_role import provision_app_role
from backend.tests.support.test_database import RUNTIME_ROLE


def test_reprovisioning_keeps_private_functions_unreachable(engine, owner_engine):
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE FUNCTION lodge_private.access_probe() RETURNS text "
                "LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog "
                "AS $$ SELECT 'private'::text $$"
            )
        )
        connection.execute(text(f"GRANT USAGE ON SCHEMA lodge_private TO {RUNTIME_ROLE}"))
        connection.execute(
            text(f"GRANT EXECUTE ON FUNCTION lodge_private.access_probe() TO {RUNTIME_ROLE}")
        )
    try:
        assert "lodge_private" not in provision_app_role(owner_engine, RUNTIME_ROLE)
        with engine.connect() as connection:
            assert not connection.scalar(
                text("SELECT has_schema_privilege(current_user, 'lodge_private', 'USAGE')")
            )
            with pytest.raises(DBAPIError, match="permission denied for schema"):
                connection.execute(text("SELECT lodge_private.access_probe()"))
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DROP FUNCTION lodge_private.access_probe()"))
