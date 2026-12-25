"""Inherited branch inputs and transfer probes stay inside reviewed SQL boundaries."""

from sqlalchemy import text


def test_private_branch_context_metadata_is_worker_only(owner_engine):
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT prosecdef,pg_get_function_result(oid) AS result,"
                "has_function_privilege('lodge_app',oid,'EXECUTE') AS runtime "
                "FROM pg_proc WHERE oid="
                "'lodge_private.access_evaluation_contexts(uuid,text,uuid)'::regprocedure"
            )
        ).one()
    assert tuple(row) == (False, "SETOF uuid", False)


def test_overlay_mutations_invalidate_access_through_an_enabled_trigger(owner_engine):
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT t.tgenabled,t.tgtype,p.prosecdef,p.proconfig,"
                "has_function_privilege('lodge_app',p.oid,'EXECUTE') AS runtime "
                "FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid "
                "WHERE t.tgrelid='project_branch_changes'::regclass "
                "AND t.tgname='lodge_access_branch_input_changed'"
            )
        ).one()
    assert (row.tgenabled, row.tgtype, row.prosecdef, row.runtime) == ("O", 29, True, False)
    assert "search_path=pg_catalog, public, pg_temp" in row.proconfig


def test_synchronous_search_writers_are_trigger_only(owner_engine):
    with owner_engine.connect() as connection:
        for name in (
            "lodge_private.lodge_insert_entity_search_terms_bulk()",
            "lodge_private.lodge_refresh_entity_search_terms_bulk_update()",
        ):
            row = connection.execute(
                text(
                    "SELECT prosecdef,proconfig,pg_get_function_result(oid) AS result,"
                    "has_function_privilege('lodge_app',oid,'EXECUTE') AS runtime "
                    "FROM pg_proc WHERE oid=CAST(:name AS regprocedure)"
                ),
                {"name": name},
            ).one()
            assert (row.prosecdef, row.result, row.runtime) == (True, "trigger", False)
            assert "search_path=pg_catalog, public, pg_temp" in row.proconfig


def test_public_transfer_evidence_probes_return_only_opaque_requirements(owner_engine):
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT prosecdef,proconfig,pg_get_function_result(p.oid) AS result "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='public' AND p.proname LIKE 'lodge_admitted_%_evidence'"
            )
        ).all()
    assert len(rows) == 2
    for row in rows:
        assert row.prosecdef and row.result == "SETOF uuid"
        assert "search_path=pg_catalog, public, pg_temp" in row.proconfig
