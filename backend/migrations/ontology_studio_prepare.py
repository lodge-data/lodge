"""Compatible, repeatable preparation for the project Ontology Studio."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import inspect, text

from backend.core.db.tenant_policies import ALL_POLICY_NAMES, install_statements, tenant_tables

_SQL = Path(__file__).parent / "sql"
_TABLE = "ontology_studio_views"
_COLUMNS = {
    "id": ("uuid", False),
    "project_id": ("uuid", False),
    "tenant_id": ("uuid", True),
    "user_id": ("uuid", False),
    "branch_id": ("uuid", True),
    "settings_json": ("jsonb", False),
    "created_at": ("timestamp with time zone", False),
    "updated_at": ("timestamp with time zone", False),
}


def _assert_retained_view_shape(connection) -> None:
    inspector = inspect(connection)
    if not inspector.has_table(_TABLE, schema="public"):
        return
    columns = connection.execute(
        text(
            "SELECT a.attname,format_type(a.atttypid,a.atttypmod),NOT a.attnotnull "
            "FROM pg_attribute a WHERE a.attrelid='public.ontology_studio_views'::regclass "
            "AND a.attnum>0 AND NOT a.attisdropped"
        )
    ).all()
    if {name: (kind, nullable) for name, kind, nullable in columns} != _COLUMNS:
        raise RuntimeError("Retained Studio preference columns differ from the reviewed schema")
    if inspector.get_pk_constraint(_TABLE, schema="public")["constrained_columns"] != ["id"]:
        raise RuntimeError("Retained Studio preference identity differs from the reviewed schema")
    foreign = {
        (
            tuple(item["constrained_columns"]),
            item["referred_schema"],
            item["referred_table"],
            tuple(item["referred_columns"]),
            item["options"].get("ondelete"),
        )
        for item in inspector.get_foreign_keys(
            _TABLE, schema="public", postgresql_ignore_search_path=True
        )
    }
    expected = {
        (("project_id",), "public", "projects", ("id",), "CASCADE"),
        (("user_id",), "public", "users", ("id",), "CASCADE"),
        (("branch_id",), "public", "project_branches", ("id",), "CASCADE"),
    }
    if foreign != expected:
        raise RuntimeError("Retained Studio preference ownership differs from the reviewed schema")
    indexes = dict(
        connection.execute(
            text(
                "SELECT indexname,indexdef FROM pg_indexes WHERE schemaname='public' "
                "AND tablename='ontology_studio_views'"
            )
        ).all()
    )
    if set(indexes) != {"ontology_studio_views_pkey", "uq_ontology_studio_view_scope"}:
        raise RuntimeError("Retained Studio preference indexes differ from the reviewed schema")
    scope = re.sub(r"\s+", "", indexes["uq_ontology_studio_view_scope"]).lower()
    if not scope.startswith("createuniqueindex") or not scope.endswith(
        "(project_id,user_id,coalesce(branch_id,'00000000-0000-0000-0000-000000000000'::uuid))"
    ):
        raise RuntimeError("Retained Studio preference scope differs from the reviewed schema")
    checks = inspector.get_check_constraints(_TABLE, schema="public")
    if (
        len(checks) != 1
        or checks[0]["name"] != "ck_ontology_studio_view_object"
        or re.sub(r"[\s()]", "", checks[0]["sqltext"]).lower()
        != "jsonb_typeofsettings_json='object'::text"
    ):
        raise RuntimeError("Retained Studio preference validation differs from the reviewed schema")
    policies = connection.execute(
        text(
            "SELECT polname,polpermissive FROM pg_policy "
            "WHERE polrelid='public.ontology_studio_views'::regclass"
        )
    ).all()
    if any(name not in {*ALL_POLICY_NAMES, "personal_studio_view"} for name, _ in policies):
        raise RuntimeError("Retained Studio preferences have an unreviewed access policy")
    if ("personal_studio_view", False) not in policies:
        raise RuntimeError("Retained Studio preferences lack restrictive owner admission")
    secured = connection.execute(
        text(
            "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class "
            "WHERE oid='public.ontology_studio_views'::regclass"
        )
    ).scalar_one()
    if not secured:
        raise RuntimeError("Retained Studio preferences are not protected by forced row security")


def prepare_ontology_studio(operations) -> None:
    """Keep old runtimes valid; retain personal settings on schema re-upgrade."""
    connection = operations.get_bind()
    _assert_retained_view_shape(connection)
    definition = (
        connection.exec_driver_sql(
            "SELECT pg_get_viewdef('public.lodge_visible_asset_references'::regclass,true)"
        )
        .scalar_one()
        .strip()
        .rstrip(";")
    )
    marker = "'ontology_studio'::text"
    if definition.count(marker) > 1:
        raise RuntimeError("Studio references contain duplicate project arms")
    if marker in definition:
        expected = (
            "SELECT 'ontology_studio'::text AS kind, projects.id, projects.id AS project_id "
            "FROM projects WHERE (SELECT lodge_has_access_principal() "
            "AS lodge_has_access_principal)"
        )
        arm = definition.rsplit("UNION ALL", 1)[-1]
        if re.sub(r"\s+", "", arm).lower() != re.sub(r"\s+", "", expected).lower():
            raise RuntimeError("Retained Studio reference arm differs from the reviewed definition")
        options = connection.exec_driver_sql(
            "SELECT reloptions FROM pg_class "
            "WHERE oid='public.lodge_visible_asset_references'::regclass"
        ).scalar_one()
        if "security_invoker=true" not in (options or []):
            raise RuntimeError("Retained Studio reference view lacks invoker security")
    if marker not in definition:
        operations.execute(
            "CREATE OR REPLACE VIEW public.lodge_visible_asset_references "
            "WITH (security_invoker=true) AS "
            + definition
            + " UNION ALL SELECT 'ontology_studio'::text,id,id FROM public.projects "
            "WHERE (SELECT public.lodge_has_access_principal())"
        )
    for filename in (
        "ontology_studio_references.sql",
        "ontology_studio_history.sql",
        "ontology_studio_private_views.sql",
    ):
        operations.execute((_SQL / filename).read_text())
    table = next(item for item in tenant_tables(connection) if item.name == _TABLE)
    for statement in install_statements(table):
        operations.execute(statement)
