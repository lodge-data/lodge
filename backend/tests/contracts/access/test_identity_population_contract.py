"""Identity comparison cannot turn an RLS-filtered population into a full snapshot."""

from sqlalchemy import text


def test_identity_population_probe_returns_only_completeness(owner_engine):
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT p.prosecdef, p.provolatile, p.proconfig, pg_get_functiondef(p.oid), "
                "pg_get_function_result(p.oid), EXISTS (SELECT 1 FROM aclexplode("
                "coalesce(p.proacl, acldefault('f', p.proowner))) a WHERE a.grantee=0 "
                "AND a.privilege_type='EXECUTE') FROM pg_proc p WHERE p.oid=to_regprocedure("
                "'public.lodge_identity_population_complete(uuid,text,uuid[],uuid)')"
            )
        ).one()
    definer, volatility, config, definition, result, public_execute = row
    assert definer and volatility == "s" and result == "boolean"
    assert not public_execute
    assert "search_path=pg_catalog, public, pg_temp" in config
    for required in (
        "lodge_has_access_principal()",
        "lodge.tenant_id",
        "e.project_id = p_project",
        "e.entity_type = p_type",
        "e.archived_at IS NULL",
        "project_main_members",
        "project_branch_changes",
        "array_remove(p_visible, NULL)",
    ):
        assert required in definition
