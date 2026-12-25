"""New workers and asset kinds must enter the shared data visibility boundary."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.modules.assets.registry import all_kinds

ROOT = Path(__file__).resolve().parents[4]


def test_every_worker_actor_has_a_reviewed_access_scope() -> None:
    policies = json.loads((ROOT / "backend/workers/access_policies.json").read_text())
    actors = {}
    for path in (ROOT / "backend/workers").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr == "actor"
                ):
                    actors[node.name] = str(path.relative_to(ROOT))
    assert set(policies) == set(actors)
    for name, policy in policies.items():
        assert policy["mode"] in {"system", "principal"}
        assert policy["source"] == actors[name]
        assert policy["reason"].strip()


def test_every_project_asset_has_a_database_access_policy(owner_engine: Engine) -> None:
    # Model Studio is a view of the project itself, whose outer membership wall
    # is not a content asset and has no project_id of its own.
    tables = {module.table_name for module in all_kinds()} - {"projects"}
    with owner_engine.connect() as connection:
        policies = set(
            connection.execute(
                text(
                    "SELECT tablename FROM pg_policies WHERE schemaname = 'public' "
                    "AND policyname = 'lodge_record_access' AND permissive = 'RESTRICTIVE'"
                )
            ).scalars()
        )
        columns = set(
            connection.execute(
                text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' "
                    "AND column_name = 'access_tuple_id'"
                )
            ).scalars()
        )
    assert tables <= columns, f"asset tables lack access tuple columns: {tables - columns}"
    assert tables <= policies, f"asset tables lack access policies: {tables - policies}"


def test_request_code_does_not_import_the_privileged_worker_pool() -> None:
    failures = []
    for directory in ("api", "modules", "core"):
        for path in (ROOT / "backend" / directory).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and node.module in {
                    "backend.workers.system_database",
                    "backend.workers.system_vectors",
                }:
                    failures.append(str(path.relative_to(ROOT)))
                elif isinstance(node, ast.Import) and any(
                    alias.name
                    in {"backend.workers.system_database", "backend.workers.system_vectors"}
                    for alias in node.names
                ):
                    failures.append(str(path.relative_to(ROOT)))
    assert not failures, f"privileged worker pool reachable from request code: {failures}"


def test_search_definers_return_identifiers_only(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        functions = connection.execute(
            text(
                "SELECT p.proname, p.prosecdef, pg_get_function_result(p.oid), p.proconfig "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname LIKE 'lodge_%_candidate_ids'"
            )
        ).all()
    assert functions
    for name, definer, result, config in functions:
        assert definer, name
        assert result in {"SETOF text", "SETOF uuid"}, (name, result)
        assert "search_path=pg_catalog, public, pg_temp" in config, name


def test_every_asset_kind_has_an_endpoint_visibility_resolver(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        definition = connection.scalar(
            text(
                "SELECT pg_get_functiondef("
                "'lodge_asset_endpoint_visible(text, uuid)'::regprocedure)"
            )
        )
    clauses = re.findall(
        r"WHEN '([^']+)' THEN\s+(.*?)(?=\s+WHEN |\s+ELSE )", definition, flags=re.S
    )
    endpoints = {}
    for kind, clause in clauses:
        body = " ".join(clause.split())
        simple = re.fullmatch(
            r"RETURN EXISTS \(SELECT 1 FROM public\.(\w+) WHERE id = p_id\);", body
        )
        if simple:
            endpoints[kind] = simple.group(1)
        elif kind == "ontology_workspace":
            assert body == (
                "RETURN EXISTS (SELECT 1 FROM public.ontology_workspaces WHERE id = p_id) "
                "OR ((SELECT lodge_has_access_principal()) AND EXISTS "
                "(SELECT 1 FROM public.projects WHERE id = p_id));"
            )
            endpoints[kind] = "ontology_workspaces"
        else:
            assert kind == "ontology_studio" and body == (
                "RETURN (SELECT lodge_has_access_principal()) AND EXISTS "
                "(SELECT 1 FROM public.projects WHERE id = p_id);"
            )
            endpoints[kind] = "projects"
    assert endpoints == {kind.kind.value: kind.table_name for kind in all_kinds()}
    assert "SECURITY DEFINER" not in definition


def test_every_record_policy_requires_an_explicit_principal(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        policies = connection.execute(
            text(
                "SELECT tablename, qual, with_check FROM pg_policies "
                "WHERE schemaname = 'public' AND policyname IN "
                "('lodge_record_access', 'lodge_vector_access', 'lodge_endpoint_access')"
            )
        ).all()
    assert policies
    for table, read, write in policies:
        assert "lodge_has_access_principal" in read, table
        assert "lodge_has_access_principal" in write, table
