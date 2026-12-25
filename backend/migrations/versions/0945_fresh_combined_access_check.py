"""Let a write see the access label its own guard created in the same statement.

``lodge_record_access_guard`` (and the projection edge guard) set a record's
``access_tuple_id`` in a BEFORE trigger by combining its own label with its
parents' labels. When that combination is new, the trigger creates it and
``lodge_access_changed`` writes the caller's visibility rows. The restrictive
``lodge_record_access`` check then read ``principal_visible_tuples`` through an
array computed with the statement's starting snapshot, which cannot see those
rows, so a writer allowed to see every parent was refused. A relationship
between two differently labelled entities was the first case seen.

Every ``lodge_record_access`` WITH CHECK now falls back, only when the cached
array misses, to ``lodge_access_tuple_visible_now``: the same lookup of the
caller's own visibility rows with a fresh snapshot. Row security on
``principal_visible_tuples`` still limits it to the caller, and only the
database writes those rows from the caller's grants, so nothing becomes
visible that was not already granted. Reads (USING) are unchanged.

``lodge_private.indexed_timeseries_policy_valid()`` pins a digest of the
timeseries tables' policies, ``entity_timeseries_cache``'s write check among
them, so the digest it holds moves with this change. Policies are altered one
short transaction at a time with lock retries, and every step is idempotent so
a deploy that stops partway can run the migration again.

Revision ID: 0945_fresh_combined_access
Revises: 0944_model_source_refusal
"""

from alembic import op
from sqlalchemy import text

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0945_fresh_combined_access"
down_revision = "0944_model_source_refusal"
branch_labels = None
depends_on = None

# How Postgres deparses the cached visibility clause of every lodge_record_access
# policy (pg_get_expr output).
_CACHED_VISIBLE = (
    "(access_tuple_id = ANY (ARRAY( SELECT principal_visible_tuples.tuple_id\n"
    "   FROM principal_visible_tuples)))"
)
_FRESH_VISIBLE = "lodge_access_tuple_visible_now(access_tuple_id)"
# The cached clause followed by the fresh fallback, exactly as Postgres stores it.
_STORED_FALLBACK = f"({_CACHED_VISIBLE} OR {_FRESH_VISIBLE})"

_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION public.lodge_access_tuple_visible_now(p_tuple uuid) RETURNS boolean
LANGUAGE sql VOLATILE SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    -- VOLATILE: a fresh snapshot sees visibility rows written earlier in the
    -- calling statement. INVOKER: lodge_access_self limits it to the caller.
    SELECT EXISTS (SELECT 1 FROM public.principal_visible_tuples WHERE tuple_id = p_tuple)
$fn$;
REVOKE ALL ON FUNCTION public.lodge_access_tuple_visible_now(uuid) FROM PUBLIC;
"""

_GUARD = "lodge_private.indexed_timeseries_policy_valid()"
# The digest the guard pins (revision 0794). :form 'live' digests the policies as
# they are; 'cached' and 'fresh' normalize every write check to one form first, so
# either digest can be computed before, during or after the change.
_GUARD_DIGEST = (
    "SELECT encode(public.digest(convert_to(string_agg(concat_ws('|',tablename,policyname,"
    "permissive,roles::text,cmd,coalesce(qual,''),CASE WHEN with_check IS NULL THEN '' "
    "WHEN CAST(:form AS text) = 'live' THEN with_check "
    "WHEN CAST(:form AS text) = 'fresh' THEN replace(replace(with_check,:stored,:cached),"
    ":cached,:stored) ELSE replace(with_check,:stored,:cached) END), E'\\n' "
    "ORDER BY tablename,policyname),'UTF8'),'sha256'),'hex') FROM pg_policies "
    "WHERE schemaname='public' AND tablename IN ('entity_timeseries_cache',"
    "'entity_timeseries_source_refs','principal_visible_tuples','projects') "
    "AND cmd IN ('SELECT','ALL')"
)


def _runtime_roles() -> list[str]:
    """Quoted roles that can already call the guard's principal check, so may call this."""
    return list(
        op.get_bind()
        .execute(
            text(
                "SELECT quote_ident(r.rolname) FROM pg_roles r WHERE NOT r.rolsuper "
                "AND has_function_privilege(r.oid, 'public.lodge_has_access_principal()', "
                "'EXECUTE') AND r.rolname NOT IN "
                "(SELECT pg_get_userbyid(p.proowner) FROM pg_proc p "
                "WHERE p.oid = 'public.lodge_has_access_principal()'::regprocedure)"
            )
        )
        .scalars()
    )


def _policy_steps(*, fresh: bool) -> list[str]:
    """ALTER POLICY steps moving every lodge_record_access write check to one form.

    A check already in the target form is skipped, so a re-run continues where a
    stopped deploy left off; a check in neither form stops the migration.
    """
    old, new = (_CACHED_VISIBLE, _STORED_FALLBACK) if fresh else (_STORED_FALLBACK, _CACHED_VISIBLE)
    checks = (
        op.get_bind()
        .execute(
            text(
                "SELECT quote_ident(c.relname), pg_get_expr(p.polwithcheck, p.polrelid) "
                "FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE p.polname = 'lodge_record_access' AND n.nspname = 'public' "
                "ORDER BY c.relname"
            )
        )
        .all()
    )
    if not checks:
        raise RuntimeError("no lodge_record_access policies found")
    steps = []
    for table, check in checks:
        if (_FRESH_VISIBLE in check) == fresh:
            continue
        if check.count(old) != 1:
            raise RuntimeError(
                f"lodge_record_access on {table} does not check visibility in the expected "
                "form; update this migration for its current WITH CHECK"
            )
        steps.append(
            f"ALTER POLICY lodge_record_access ON public.{table} "
            f"WITH CHECK ({check.replace(old, new)})"
        )
    return steps


def _digest(form: str) -> str:
    return (
        op.get_bind()
        .execute(
            text(_GUARD_DIGEST),
            {"form": form, "stored": _STORED_FALLBACK, "cached": _CACHED_VISIBLE},
        )
        .scalar_one()
    )


def _repin_guard(*, fresh: bool) -> None:
    """Point the indexed timeseries guard at the digest of the policies now in place."""
    cached, with_fallback = _digest("cached"), _digest("fresh")
    old, new = (cached, with_fallback) if fresh else (with_fallback, cached)
    if _digest("live") != new:
        raise RuntimeError("the timeseries policies did not reach the form this migration wrote")
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(to_regprocedure(:signature))"), {"signature": _GUARD}
    )
    if definition is None or f"'{new}'" in definition:
        return
    if definition.count(f"'{old}'") != 1:
        raise RuntimeError(f"{_GUARD} no longer pins the reviewed policy digest")
    op.execute(text(definition.replace(f"'{old}'", f"'{new}'").replace(":", "\\:")))


def upgrade() -> None:
    op.execute(_FUNCTION_SQL)
    for role in _runtime_roles():
        op.execute(
            f"GRANT EXECUTE ON FUNCTION public.lodge_access_tuple_visible_now(uuid) TO {role}"
        )
    execute_with_lock_retries(op, _policy_steps(fresh=True))
    _repin_guard(fresh=True)


def downgrade() -> None:
    execute_with_lock_retries(op, _policy_steps(fresh=False))
    _repin_guard(fresh=False)
    op.execute("DROP FUNCTION IF EXISTS public.lodge_access_tuple_visible_now(uuid)")
