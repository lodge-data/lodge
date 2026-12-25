"""Tenant access vocabulary, activation half (revision 0829).

Runs only after every API container and unfinished worker execution runs the
release that resolves dimensions through the name bindings
(``tenant_access_vocabulary`` prepared them). It does what the previous release
cannot survive:

1. ``objects``: rewrite guard, qualifying trigger, shared-tuple fence, unify
   function, and the saved copies of everything about to change;
2. ``functions``: every function that asserted "same project" switches to the
   tenant, in one transaction, so the old and new rules never run together;
3. ``keys``: dimension keys become project qualified, so two projects can both
   have a ``pii`` dimension in one tenant;
4. ``constraints``: tenant-wide key uniqueness replaces per-project uniqueness;
5. ``foreign_keys``: references that named the tuple's project name the tuple
   alone, added unvalidated, validated without blocking, then swapped and
   renamed to match their new columns.
"""

from __future__ import annotations

import re
import time

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import OperationalError

from backend.core.db.migration_timeouts import bounded_concurrent_migration_ddl
from backend.migrations.lock_retry import (
    LOCK_RETRY_ATTEMPTS,
    LOCK_RETRY_PAUSE_SECONDS,
    _lock_not_available,
)
from backend.migrations.tenant_access_function_edits import EDITS
from backend.migrations.tenant_access_patches import apply
from backend.migrations.tenant_access_vocabulary import (
    PREFIX,
    SQL,
    phase,
    run_sql,
    scalar,
    steps,
)

_OBJECTS_SQL = SQL / "0829_activate_objects.sql"
_GUARDS_SQL = SQL / "0829_activate_guards.sql"
_UNIFY_SQL = (SQL / "0829_unify_helpers.sql", SQL / "0829_unify_access_dimensions.sql")
_BACKUP = "lodge_private.migration_0829_functions"
_FOREIGN_KEYS = "lodge_private.migration_0829_foreign_keys"
_PROGRESS = "lodge_private.migration_0829_progress"
# Every row that records an access requirement, and the columns naming its tuples.
GUARDED_TABLES = (
    ("public.access_aggregate_releases", ("access_tuple_id",)),
    ("public.access_requirement_contributions", ("tuple_id",)),
    ("lodge_private.classification_instance_effects", ("tuple_id",)),
    ("lodge_private.history_operation_requirements", ("tuple_id",)),
    ("lodge_private.operation_rule_contributions", ("tuple_id",)),
    ("lodge_private.property_rule_contributions", ("tuple_id",)),
    ("lodge_private.sealed_requirements", ("tuple_id",)),
    ("lodge_private.pipeline_snapshot_evidence", ("export_tuple", "read_tuple")),
)
_GUARD_TRIGGER = "lodge_access_tuple_scope"
_VALIDATE_STATEMENT_TIMEOUT_MS = 90 * 60 * 1_000
_TENANT_KEY = "access_dimensions_tenant_id_key_key"
_TENANTLESS_KEY = "ux_access_dimensions_tenantless_key"
_AUTHORITY_OLD = "access_key_authorities_dimension_id_key_id_holder_kind_hold_key"

# Functions the SQL file replaces outright (their old text is saved before).
_REPLACED = (
    "public.lodge_access_dimension_is_system(text)",
    "public.lodge_access_validate()",
    "lodge_private.tuple_allows(uuid,jsonb,uuid[],text,text)",
    "public.lodge_refresh_access_visibility(uuid,text,text)",
    "public.lodge_access_changed()",
    "public.lodge_combine_access_tuples(uuid,uuid[])",
    "public.lodge_intern_access_tuple(uuid,jsonb,uuid[])",
    "public.lodge_access_vocabulary_delete_guard()",
    "public.lodge_access_grants_changed()",
)
# Functions the SQL files add (dropped by the downgrade).
# ``test_tenant_vocabulary_migration`` checks both lists against the SQL files.
_ADDED = (
    "public.lodge_access_project_governs(uuid,uuid,uuid)",
    "public.lodge_access_note_tuple_use(uuid,uuid)",
    "public.lodge_access_project_shares_vocabulary(uuid)",
    "public.lodge_access_dimension_qualify()",
    "public.lodge_access_vocabulary_rewrite()",
    "public.lodge_access_lock_scope(uuid)",
    "public.lodge_access_tuple_scope_guard()",
    "lodge_private.note_shared_tuples(uuid)",
    "lodge_private.begin_access_rewrite()",
    "lodge_private.end_access_rewrite()",
    "lodge_private.tuple_allows_in_scope(uuid,jsonb,uuid[],text,text)",
    "lodge_private.remap_ids(jsonb,jsonb)",
    "lodge_private.remap_requirement(jsonb,uuid[],jsonb,jsonb)",
    "lodge_private.unify_follow_references(jsonb,jsonb)",
    "public.lodge_unify_access_dimensions(uuid,uuid[],text,text)",
)


def _definition(signature: str) -> str:
    text = scalar("SELECT pg_get_functiondef(to_regprocedure(:s))", s=signature)
    if not isinstance(text, str):
        raise RuntimeError(f"{signature} is missing; 0829 expects the 0821 access functions")
    return text


def _body_digest(signature: str) -> str:
    return str(
        scalar(
            "SELECT encode(public.digest(convert_to(prosrc, 'UTF8'), 'sha256'), 'hex') "
            "FROM pg_proc WHERE oid = to_regprocedure(:s)",
            s=signature,
        )
    )


def _pinned_dependants() -> dict[str, tuple[str, list[str]]]:
    """Functions that pin the SHA-256 of a function this migration rewrites.

    The indexed time-series probes accept a reviewed body of
    ``lodge_hidden_properties`` by its digest and fall back to the ordinary
    query otherwise. Their copy of the digest is replaced when the body changes,
    and their old text is saved so the downgrade restores it.
    """
    pinned: dict[str, tuple[str, list[str]]] = {}
    for signature in (*_REPLACED, *EDITS):
        digest = _body_digest(signature)
        dependants = [
            str(row[0])
            for row in op.get_bind().execute(
                sa.text(
                    "SELECT oid::regprocedure::text FROM pg_proc WHERE prosrc LIKE :pattern "
                    "AND oid <> to_regprocedure(:s)"
                ),
                {"pattern": f"%{digest}%", "s": signature},
            )
        ]
        for dependant in dependants:
            op.execute(
                sa.text(f"INSERT INTO {_BACKUP} VALUES (:s, :d) ON CONFLICT DO NOTHING").bindparams(
                    s=dependant, d=_definition(dependant)
                )
            )
        if dependants:
            pinned[signature] = (digest, dependants)
    return pinned


def _repin(pinned: dict[str, tuple[str, list[str]]]) -> None:
    for signature, (old, dependants) in pinned.items():
        new = _body_digest(signature)
        if new == old:
            continue
        for dependant in dependants:
            op.execute(sa.text(_definition(dependant).replace(old, new)))


def _done(name: str) -> bool:
    return bool(scalar(f"SELECT 1 FROM {_PROGRESS} WHERE phase = :p", p=name))


def _mark(name: str) -> None:
    op.execute(
        sa.text(f"INSERT INTO {_PROGRESS} VALUES (:p) ON CONFLICT DO NOTHING").bindparams(p=name)
    )


def upgrade() -> None:
    """Resumable: each unit records itself, and every step inside a unit is idempotent,
    so a rerun after a failure continues instead of repeating.

    Units commit separately so no lock outlives its step: the relation locks the
    objects take (new tables reference ``projects``, a trigger on
    ``access_dimensions``) are released before the function swap and the key
    rewrite run, and each step retries when a writer holds its lock.
    """
    op.execute(sa.text(f"CREATE TABLE IF NOT EXISTS {_PROGRESS}(phase text PRIMARY KEY)"))
    if not _done("objects"):
        _install_objects()
    if not _done("functions"):
        _swap_functions()
    if not _done("keys"):
        _qualify_keys()
    with phase("guards"):
        steps(*_guard_triggers())
    with phase("constraints"):
        steps(
            "ALTER TABLE public.access_dimensions DROP CONSTRAINT IF EXISTS "
            "access_dimensions_project_id_key_key",
            f"ALTER TABLE public.access_dimensions DROP CONSTRAINT IF EXISTS {_TENANT_KEY}",
            f"ALTER TABLE public.access_dimensions ADD CONSTRAINT {_TENANT_KEY} "
            "UNIQUE (tenant_id, key)",
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_TENANTLESS_KEY} "
            "ON public.access_dimensions (project_id, key) WHERE tenant_id IS NULL",
            # A shared dimension has authority rows from each project that uses it.
            f"ALTER TABLE public.access_key_authorities DROP CONSTRAINT IF EXISTS {_AUTHORITY_OLD}",
        )
    with phase("foreign_keys"):
        _swap_foreign_keys()


def _install_objects() -> None:
    with phase("objects"):
        op.execute(
            sa.text(
                f"CREATE TABLE IF NOT EXISTS {_BACKUP}(signature text PRIMARY KEY, definition text)"
            )
        )
        op.execute(
            sa.text(
                f"CREATE TABLE IF NOT EXISTS {_FOREIGN_KEYS}(child text, name text, "
                "new_name text, definition text, PRIMARY KEY (child, name))"
            )
        )
        for signature in (*_REPLACED, *EDITS):
            op.execute(
                sa.text(f"INSERT INTO {_BACKUP} VALUES (:s, :d) ON CONFLICT DO NOTHING").bindparams(
                    s=signature, d=_definition(signature)
                )
            )
        for path in (_OBJECTS_SQL, *_UNIFY_SQL):
            run_sql(path)
        _mark("objects")


def _swap_functions() -> None:
    """Every function that asserted "same project" switches to the tenant, atomically."""
    with phase("functions"):
        pinned = _pinned_dependants()
        op.execute(sa.text(_GUARDS_SQL.read_text()))
        for signature, edits in EDITS.items():
            op.execute(apply(signature, _definition(signature), edits))
        _repin(pinned)
        _mark("functions")


def _qualify_keys() -> None:
    with phase("keys"):
        # The qualifying trigger was committed with the objects, so this holds only row locks.
        op.execute("SELECT lodge_private.begin_access_rewrite()")
        op.execute(
            "UPDATE public.access_dimensions "
            "SET key = public.lodge_access_qualify(project_id, key) "
            f"WHERE qualified AND key !~ '^{PREFIX}'"
        )
        op.execute("SELECT lodge_private.end_access_rewrite()")
        _mark("keys")


def _guard_triggers() -> list[str]:
    """One trigger per table, firing when a tuple column or the row's own scope changes."""
    statements = []
    for table, columns in GUARDED_TABLES:
        schema, _, name = table.partition(".")
        scope = [
            str(column)
            for (column,) in op.get_bind().execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema = :s "
                    "AND table_name = :t AND column_name IN ('project_id', 'tenant_id') "
                    "ORDER BY column_name DESC"
                ),
                {"s": schema, "t": name},
            )
        ]
        statements.append(
            f"CREATE OR REPLACE TRIGGER {_GUARD_TRIGGER} BEFORE INSERT OR UPDATE OF "
            f"{', '.join((*columns, *scope))} ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION "
            "public.lodge_access_tuple_scope_guard("
            f"{', '.join(repr(column) for column in columns)})"
        )
    return statements


def _composite_foreign_keys() -> list[tuple[str, str, str]]:
    rows = op.get_bind().execute(
        sa.text(
            "SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid) "
            "FROM pg_constraint c WHERE c.contype = 'f' "
            "AND c.confrelid = 'public.access_tuples'::regclass "
            "AND pg_get_constraintdef(c.oid) LIKE '%REFERENCES access_tuples(id, project_id)%' "
            "ORDER BY 1, 2"
        )
    )
    return [(str(child), str(name), str(definition)) for child, name, definition in rows]


def _relaxed(definition: str) -> str:
    """The same reference on the tuple's identifier alone."""
    relaxed = re.sub(r"\((\w+), project_id\)", r"(\1)", definition, count=1)
    return relaxed.replace(
        "REFERENCES access_tuples(id, project_id)", "REFERENCES access_tuples(id)"
    )


def renamed(name: str) -> str:
    """The constraint name Postgres would give the reference now that it names one column."""
    return name.replace("_project_id_fkey", "_fkey")


def _ensure_constraint(table: str, name: str, definition: str) -> str:
    """Add a constraint unless it is there; a rerun must not drop what references depend on."""
    return (
        "DO $do$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = "
        f"'{name}' AND conrelid = '{table}'::regclass) THEN "
        f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}; END IF; END $do$"
    )


def _constraint(child: str, name: str) -> bool | None:
    """None when the constraint is absent, else whether it is validated."""
    row = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT convalidated FROM pg_constraint "
                "WHERE conrelid = CAST(:c AS regclass) AND conname = :n"
            ),
            {"c": child, "n": name},
        )
        .first()
    )
    return None if row is None else bool(row[0])


def _validate(child: str, name: str) -> None:
    """Validate without blocking writers, retrying while a lock is held; skip if done."""
    if _constraint(child, name):
        return
    for attempt in range(1, LOCK_RETRY_ATTEMPTS + 1):
        try:
            with op.get_context().autocommit_block():
                with bounded_concurrent_migration_ddl(
                    op.get_bind(),
                    lock_timeout_ms=250,
                    statement_timeout_ms=_VALIDATE_STATEMENT_TIMEOUT_MS,
                ):
                    op.execute(f"ALTER TABLE {child} VALIDATE CONSTRAINT {name}")
            return
        except OperationalError as exc:
            if not _lock_not_available(exc) or attempt == LOCK_RETRY_ATTEMPTS:
                raise
            time.sleep(LOCK_RETRY_PAUSE_SECONDS)


def _add_not_valid(child: str, name: str, definition: str) -> None:
    if _constraint(child, name) is None:
        steps(f"ALTER TABLE {child} ADD CONSTRAINT {name} {definition} NOT VALID")


def _swap_foreign_keys() -> None:
    keys = _composite_foreign_keys()
    for child, name, definition in keys:
        op.execute(
            sa.text(
                f"INSERT INTO {_FOREIGN_KEYS} VALUES (:c, :n, :r, :d) ON CONFLICT DO NOTHING"
            ).bindparams(c=child, n=name, r=renamed(name), d=definition)
        )
    for child, name, definition in keys:
        _add_not_valid(child, f"{name}_t", _relaxed(definition))
    for child, name, _definition_text in keys:
        _validate(child, f"{name}_t")
    # One short transaction drops every project-keyed reference and renames its
    # replacement, so the tuples table is locked once. A rerun after it committed
    # finds no project-keyed reference left and only drops the tuple constraints.
    swap = [
        "\n".join(
            f"ALTER TABLE {child} DROP CONSTRAINT {name};\n"
            f"ALTER TABLE {child} RENAME CONSTRAINT {name}_t TO {renamed(name)};"
            for child, name, _definition_text in keys
        )
    ]
    steps(
        *(swap if keys else []),
        "ALTER TABLE public.access_tuples DROP CONSTRAINT IF EXISTS "
        "access_tuples_project_id_fingerprint_key",
        "ALTER TABLE public.access_tuples DROP CONSTRAINT IF EXISTS "
        "access_tuples_id_project_id_key",
    )


def downgrade() -> None:
    """Resumable like the upgrade: every step tolerates having already run."""
    if scalar("SELECT to_regclass(:t)", t=_BACKUP) is None:
        return
    combined = [
        str(row[0])
        for row in op.get_bind().execute(
            sa.text(
                "SELECT d.id FROM public.access_dimensions d WHERE EXISTS ("
                "SELECT 1 FROM public.access_dimension_names n WHERE n.dimension_id = d.id "
                "AND (n.project_id <> d.project_id "
                "OR n.name <> public.lodge_access_local_key(d.key))) ORDER BY d.id LIMIT 20"
            )
        )
    ]
    shared = scalar("SELECT 1 FROM lodge_private.access_shared_tuple_projects LIMIT 1")
    if combined or shared:
        raise RuntimeError(
            "Dimensions were combined across projects "
            f"({', '.join(combined) or 'tuples are shared between projects'}). The previous "
            "release keeps one dimension per project and cannot represent them, and Lodge "
            "cannot split them back automatically. Restore the database from a backup taken "
            "before the first combine, or stay on revision 0829."
        )
    clash = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT project_id, public.lodge_access_local_key(key) "
                "FROM public.access_dimensions GROUP BY 1, 2 HAVING count(*) > 1 LIMIT 1"
            )
        )
        .first()
    )
    if clash:
        raise RuntimeError(
            f"project {clash[0]} has two dimensions that would both be keyed {clash[1]!r} once "
            "project prefixes are removed (a tenant-wide dimension and a project one). Rename "
            "or delete one before downgrading."
        )
    with phase("downgrade_unique"):
        # Keys of different projects share a local key, so the tenant-wide uniqueness
        # goes first; the per-project rule holds for the qualified keys too.
        steps(
            f"ALTER TABLE public.access_dimensions DROP CONSTRAINT IF EXISTS {_TENANT_KEY}",
            f"DROP INDEX IF EXISTS public.{_TENANTLESS_KEY}",
            _ensure_constraint(
                "public.access_dimensions",
                "access_dimensions_project_id_key_key",
                "UNIQUE (project_id, key)",
            ),
        )
    with phase("downgrade_keys"):
        op.execute("SELECT lodge_private.begin_access_rewrite()")
        op.execute(
            "UPDATE public.access_dimensions SET key = public.lodge_access_local_key(key) "
            f"WHERE key ~ '^{PREFIX}'"
        )
        op.execute("SELECT lodge_private.end_access_rewrite()")
    with phase("downgrade_constraints"):
        steps(
            _ensure_constraint(
                "public.access_key_authorities",
                _AUTHORITY_OLD,
                "UNIQUE NULLS NOT DISTINCT (dimension_id, key_id, holder_kind, holder_id)",
            ),
            _ensure_constraint(
                "public.access_tuples",
                "access_tuples_project_id_fingerprint_key",
                "UNIQUE (project_id, fingerprint)",
            ),
            _ensure_constraint(
                "public.access_tuples", "access_tuples_id_project_id_key", "UNIQUE (id, project_id)"
            ),
        )
        _restore_foreign_keys()
        # The guards go only once the references that replace them are back.
        steps(
            *(
                f"DROP TRIGGER IF EXISTS {_GUARD_TRIGGER} ON {table}"
                for table, _columns in GUARDED_TABLES
            )
        )
    with phase("downgrade_functions"):
        definitions = [
            row[0]
            for row in op.get_bind().execute(
                sa.text(f"SELECT definition FROM {_BACKUP} ORDER BY signature")
            )
        ]
        steps(
            *definitions,
            "DROP TRIGGER IF EXISTS lodge_access_dimension_qualify ON public.access_dimensions",
            "DROP TABLE IF EXISTS lodge_private.access_shared_tuple_projects",
            "DROP TABLE IF EXISTS lodge_private.access_rewrite_tokens",
            "DROP TABLE IF EXISTS lodge_private.access_vocabulary_unifications",
            *(f"DROP FUNCTION IF EXISTS {signature}" for signature in _ADDED),
            *(f"DROP TABLE IF EXISTS {table}" for table in (_BACKUP, _FOREIGN_KEYS, _PROGRESS)),
        )


def _restore_foreign_keys() -> None:
    saved = [
        (str(child), str(name), str(new), str(definition))
        for child, name, new, definition in op.get_bind().execute(
            sa.text(f"SELECT child, name, new_name, definition FROM {_FOREIGN_KEYS} ORDER BY 1, 2")
        )
    ]
    pending = [
        entry
        for entry in saved
        if not scalar(
            "SELECT 1 FROM pg_constraint WHERE conrelid = CAST(:c AS regclass) AND conname = :n "
            "AND pg_get_constraintdef(oid) LIKE '%REFERENCES access_tuples(id, project_id)%'",
            c=entry[0],
            n=entry[1],
        )
    ]
    for child, name, _new, definition in pending:
        _add_not_valid(child, f"{name}_p", definition)
    for child, name, _new, _definition_text in pending:
        _validate(child, f"{name}_p")
    if pending:
        steps(
            "\n".join(
                f"ALTER TABLE {child} DROP CONSTRAINT IF EXISTS {new};\n"
                f"ALTER TABLE {child} RENAME CONSTRAINT {name}_p TO {name};"
                for child, name, new, _definition_text in pending
            )
        )
