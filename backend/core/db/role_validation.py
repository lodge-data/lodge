"""Verify the database role actually enforces the policies a connection relies on."""

from __future__ import annotations

from typing import Any

ROLE_STATE_SQL = """
SELECT r.rolsuper, r.rolbypassrls,
       EXISTS (
           SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname IN ('public', 'lodge_private') AND c.relrowsecurity
             AND pg_has_role(r.oid, c.relowner, 'USAGE')
       ) AS owns_policed_table,
       EXISTS (
           SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           JOIN pg_attribute a ON a.attrelid = c.oid
           WHERE n.nspname = 'public' AND c.relrowsecurity
             AND a.attname = 'access_tuple_id' AND NOT a.attisdropped
             AND NOT pg_has_role(r.oid, c.relowner, 'USAGE')
       ) AS cannot_bypass_governed_table,
       EXISTS (
           SELECT 1 FROM pg_roles actor CROSS JOIN pg_roles target
           WHERE actor.rolname IN (current_user, session_user)
             AND pg_has_role(actor.oid, target.oid, 'SET')
             AND (target.rolsuper OR target.rolbypassrls OR EXISTS (
                 SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname IN ('public', 'lodge_private')
                   AND c.relrowsecurity AND c.relowner = target.oid
             ))
       ) AS can_assume_privileged_role
FROM pg_roles r WHERE r.rolname = current_user
"""


def validate_role_state(state: tuple[bool, bool, bool, bool, bool], *, system: bool) -> None:
    superuser, bypass, owns, blocked, can_assume = state
    if system:
        if not (superuser or bypass) and blocked:
            raise RuntimeError("system worker database role cannot bypass governed table policies")
    elif superuser or bypass or owns or can_assume:
        raise RuntimeError("runtime database role must be a non-owner without BYPASSRLS")


def check_connection_role(dbapi_connection: Any, *, system: bool) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(ROLE_STATE_SQL)
        state = cursor.fetchone()
        if state is None:
            raise RuntimeError("cannot verify database role")
        validate_role_state(state, system=system)
    finally:
        cursor.close()
        dbapi_connection.rollback()
