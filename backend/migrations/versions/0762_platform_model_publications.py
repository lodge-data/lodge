"""Activate certified shared model bindings after all producer generations converge."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.db.migration_timeouts import bounded_concurrent_migration_ddl
from backend.core.db.tenant_policies import install_statements, tenant_tables
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.migrations.model_serving_schema_custody import serving_schema_definition

revision = "0762"
down_revision = "0761"
branch_labels = None
depends_on = None
requires_runtime_convergence = True

_SQL = Path(__file__).parents[1] / "sql"
_GUARD = "    PERFORM lodge_private.require_model_publication(kind,identity,command);\n"
_ANCHOR = (
    "    subject:=lodge_private.model_serving_subject(kind,identity); body:=subject->'body';\n"
)


def _original_subject() -> str:
    source = (_SQL / "0744_model_serving_intents.sql").read_text()
    start = source.index("CREATE FUNCTION lodge_private.model_serving_subject(")
    end = source.index("$fn$;", start) + len("$fn$;")
    return source[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def upgrade() -> None:
    serving = serving_schema_definition("active")
    if serving.count(_ANCHOR) != 1:
        raise RuntimeError("Canonical serving publication guard location changed")
    current = op.get_bind().scalar(
        text(
            "SELECT prosrc FROM pg_proc WHERE oid="
            "'public.lodge_model_serving_intent(text,text,text)'::regprocedure"
        )
    )
    if current != serving.split("$fn$")[1]:
        raise RuntimeError("Canonical active serving receiver changed")
    with bounded_concurrent_migration_ddl(
        op.get_bind(), lock_timeout_ms=250, statement_timeout_ms=5_000
    ):
        op.execute((_SQL / "0762_model_qualification_jobs.sql").read_text())
        publication = (_SQL / "0762_platform_model_publications.sql").read_text()
        if publication.count("%DEFAULT_MODEL_SCOPE%") != 1:
            raise RuntimeError("Canonical published-default scope location changed")
        default_scope = (
            "other.project_branch_id IS NOT DISTINCT FROM d.project_branch_id OR ("
            + main_owned_sql("other", table="model_assets")
            + " AND NOT EXISTS(SELECT 1 FROM public.project_branch_changes change "
            "WHERE change.branch_id=d.project_branch_id AND change.resource_kind='model' "
            "AND change.logical_resource_id=other.id))"
        )
        op.execute(publication.replace("%DEFAULT_MODEL_SCOPE%", default_scope))
        # Canonical tenant policies compose with the stricter qualification and
        # binding policies above; they do not grant access around either one.
        tables = {table.name: table for table in tenant_tables(op.get_bind())}
        for name in ("model_qualification_runs", "platform_model_bindings"):
            for statement in install_statements(tables[name]):
                op.execute(statement)
        subject = _original_subject().replace(
            "    body:=body||jsonb_build_object('execution_contract',(",
            "    body:=body||lodge_private.model_publication_identity(p_kind,p_id);\n"
            "    body:=body||jsonb_build_object('execution_contract',(",
            1,
        )
        op.execute(subject)
        op.execute(serving.replace(_ANCHOR, _GUARD + _ANCHOR, 1))


def downgrade() -> None:
    # Protected history must retain its exact publication identity and guarded readers.
    if op.get_bind().scalar(text("SELECT EXISTS(SELECT 1 FROM platform_model_bindings)")):
        raise RuntimeError("Retain the guarded runtime while shared model history exists")
    if op.get_bind().scalar(text("SELECT EXISTS(SELECT 1 FROM model_qualification_runs)")):
        raise RuntimeError(
            "Retain the guarded runtime while protected qualification history exists"
        )
    with bounded_concurrent_migration_ddl(
        op.get_bind(), lock_timeout_ms=250, statement_timeout_ms=5_000
    ):
        op.execute(serving_schema_definition("active"))
        op.execute(_original_subject())
        op.execute("DROP FUNCTION public.lodge_model_publication(text,text,text)")
        op.execute("DROP FUNCTION public.lodge_model_publication_available(uuid)")
        op.execute("DROP FUNCTION lodge_private.require_model_publication(text,uuid,text)")
        op.execute("DROP FUNCTION lodge_private.model_publication_identity(text,uuid)")
        op.execute("DROP FUNCTION lodge_private.model_publication_profile(uuid)")
        op.execute("DROP TABLE public.platform_model_bindings")
        op.execute("DROP TABLE public.platform_model_publications")
        op.execute("DROP FUNCTION public.lodge_model_qualification(text,text,text)")
        op.execute("DROP FUNCTION lodge_private.model_qualification_publication(uuid,uuid)")
        op.execute(
            "DROP FUNCTION lodge_private.model_qualification_file(uuid,uuid,uuid,text,boolean)"
        )
        op.execute("DROP FUNCTION lodge_private.require_model_qualification(uuid,uuid)")
        op.execute("DROP FUNCTION lodge_private.model_qualification_model(uuid,uuid,boolean)")
        op.execute("DROP FUNCTION lodge_private.require_model_qualification_request(uuid,uuid)")
        op.execute("DROP FUNCTION lodge_private.model_qualification_provider(uuid)")
        op.execute("DROP FUNCTION lodge_private.model_qualification_request(uuid)")
        op.execute("DROP TABLE lodge_private.model_qualification_receipts")
        op.execute("DROP TABLE public.model_qualification_runs")
