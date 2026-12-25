"""Exact preparation and activation bodies for canonical serving schema evidence."""

from pathlib import Path
from typing import Literal

from sqlalchemy import text

from backend.migrations.lock_retry import execute_with_lock_retries

Phase = Literal["original", "prepared", "active"]
_PHASES: tuple[Phase, ...] = ("original", "prepared", "active")
_SQL = Path(__file__).parent / "sql"
_COMPAT_OPEN = """    IF saved.schema_markings IS NULL AND (
        (command='require' AND p_data IS NULL)
        OR (command='protect' AND p_data IS NOT NULL
            AND p_data::jsonb-ARRAY['read_tuples','export_tuples']='{}'::jsonb
            AND jsonb_typeof(p_data::jsonb->'read_tuples')='array'
            AND jsonb_typeof(p_data::jsonb->'export_tuples')='array')) THEN
        schema_keys:='{}';
    ELSE
"""
_COMPAT_CLOSE = "    END IF; -- schema preparation compatibility\n"
_EXPORT_REPLAY_KEYS = "ARRAY[''full_messages'',''model_session_state'']::text[]"
_EXPORT_PRIVATE_KEYS = (
    "ARRAY[''full_messages'',''model_session_state'',''native_model_admissions'']::text[]"
)


def admin_export_definition(*, guarded: bool = True) -> str:
    source = (_SQL / "0738_admin_export_receiver.sql").read_text()
    begin = source.index("CREATE FUNCTION lodge_admin_export(")
    end = source.index("$fn$;", begin) + len("$fn$;")
    definition = source[begin:end].replace(
        "CREATE FUNCTION lodge_admin_export",
        "CREATE OR REPLACE FUNCTION public.lodge_admin_export",
        1,
    )
    if definition.count(_EXPORT_REPLAY_KEYS) != 1:
        raise RuntimeError("Administrative export privacy projection is not exact")
    return definition.replace(_EXPORT_REPLAY_KEYS, _EXPORT_PRIVATE_KEYS) if guarded else definition


def _admin_export_catalog(op):
    return (
        op.get_bind()
        .execute(
            text(
                "SELECT prosrc,prosecdef,proconfig FROM pg_proc WHERE oid="
                "'public.lodge_admin_export(text,text)'::regprocedure"
            )
        )
        .one()
    )


def preserve_admin_export_privacy(op) -> None:
    """Durable message admissions remain private after a custody schema downgrade."""
    current = _admin_export_catalog(op)
    bodies = {admin_export_definition(guarded=value).split("$fn$")[1] for value in (False, True)}
    if (
        current.prosrc not in bodies
        or not current.prosecdef
        or current.proconfig != ["search_path=pg_catalog, public, pg_temp"]
    ):
        raise RuntimeError("Unexpected canonical administrative export definition")
    execute_with_lock_retries(
        op,
        [
            "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s';\n"
            + admin_export_definition()
        ],
        attempts=3,
    )


def serving_schema_definition(phase: Phase) -> str:
    if phase == "original":
        source = (_SQL / "0744_model_serving_intents.sql").read_text()
        begin = source.index("CREATE FUNCTION lodge_model_serving_intent(")
        end = source.index("$fn$;", begin) + len("$fn$;")
        return source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    source = (_SQL / "0754a_model_serving_schema_custody.sql").read_text()
    if phase == "active":
        if source.count(_COMPAT_OPEN) != 1 or source.count(_COMPAT_CLOSE) != 1:
            raise RuntimeError("Serving schema preparation guard is not exact")
        source = source.replace(_COMPAT_OPEN, "").replace(_COMPAT_CLOSE, "")
    return source


def _body(phase: Phase) -> str:
    return serving_schema_definition(phase).split("$fn$")[1]


def install_serving_schema(op, phase: Phase, *, allow_deactivation: bool = False) -> None:
    current = (
        op.get_bind()
        .execute(
            text(
                "SELECT prosrc,prosecdef,proconfig FROM pg_proc WHERE oid="
                "'public.lodge_model_serving_intent(text,text,text)'::regprocedure"
            )
        )
        .one()
    )
    if (
        current.prosrc not in {_body(value) for value in _PHASES}
        or not current.prosecdef
        or current.proconfig != ["search_path=pg_catalog, public, pg_temp"]
    ):
        raise RuntimeError("Unexpected canonical serving intent definition")
    # A preparation rerun must never reopen a completed activation.
    if phase == "prepared" and current.prosrc == _body("active") and not allow_deactivation:
        return
    execute_with_lock_retries(
        op,
        [
            "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s';\n"
            + serving_schema_definition(phase)
        ],
        attempts=3,
    )


def prepare_serving_schema(op) -> None:
    preserve_admin_export_privacy(op)
    execute_with_lock_retries(
        op,
        [
            """
            SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s';
            ALTER TABLE lodge_private.model_serving_intents
                ADD COLUMN IF NOT EXISTS schema_markings uuid[];
            DO $schema$
            BEGIN
                IF NOT EXISTS(SELECT 1 FROM pg_attribute
                    WHERE attrelid='lodge_private.model_serving_intents'::regclass
                      AND attname='schema_markings' AND NOT attisdropped
                      AND atttypid='uuid[]'::regtype AND NOT attnotnull
                      AND NOT atthasdef AND attgenerated='' AND attidentity='') THEN
                    RAISE EXCEPTION 'Unexpected serving schema custody column';
                END IF;
            END $schema$;
            """
        ],
        attempts=3,
    )
    install_serving_schema(op, "prepared")


def verify_serving_schema(op, *, active: bool | None = None) -> None:
    row = (
        op.get_bind()
        .execute(
            text(
                "SELECT prosrc,EXISTS(SELECT 1 FROM pg_attribute "
                "WHERE attrelid='lodge_private.model_serving_intents'::regclass "
                "AND attname='schema_markings' AND NOT attisdropped "
                "AND atttypid='uuid[]'::regtype AND NOT attnotnull AND NOT atthasdef "
                "AND attgenerated='' AND attidentity='') AS column_valid "
                "FROM pg_proc WHERE oid="
                "'public.lodge_model_serving_intent(text,text,text)'::regprocedure"
            )
        )
        .one()
    )
    phases: tuple[Phase, ...] = ("prepared", "active")
    if active is not None:
        phases = ("active",) if active else ("prepared",)
    if not row.column_valid or row.prosrc not in {_body(phase) for phase in phases}:
        raise RuntimeError("Canonical serving schema custody preparation is incomplete")
    export = _admin_export_catalog(op)
    if (
        export.prosrc != admin_export_definition().split("$fn$")[1]
        or not export.prosecdef
        or export.proconfig != ["search_path=pg_catalog, public, pg_temp"]
    ):
        raise RuntimeError("Canonical administrative export privacy preparation is incomplete")


def remove_serving_schema(op) -> None:
    preserve_admin_export_privacy(op)
    install_serving_schema(op, "original", allow_deactivation=True)
    execute_with_lock_retries(
        op,
        [
            "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s'; "
            "ALTER TABLE lodge_private.model_serving_intents DROP COLUMN IF EXISTS schema_markings"
        ],
        attempts=3,
    )
