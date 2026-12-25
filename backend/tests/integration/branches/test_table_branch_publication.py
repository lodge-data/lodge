"""An exact fork receipt precedes writes and cannot escape final byte proof."""

import copy
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.access import branch_copies
from backend.core.tables.ingestion import branch_snapshot
from backend.core.tables.ingestion.branching import require_branch_owned_table
from backend.modules.object_storage import get_object_storage
from backend.tests.integration.branches.test_table_branch_copy_certificates import _branch
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


def test_locked_old_receipt_does_not_block_other_project_publication(copied_world, monkeypatch):
    from backend.core.auth.base import AuthUser
    from backend.core.tables.transactions.copy_table import copy_selected_table
    from backend.tests.integration.tabular.test_governed_table_reader import World
    from backend.tests.support.data_access import make_access_fixture

    w = copied_world
    other_fixture = make_access_fixture(w.owner_engine)
    with system(monkeypatch):
        other = World(w.owner_engine, w.engine, other_fixture, w.storage_format)
    other.grant(other_fixture.first, other_fixture.second)
    user = AuthUser(
        user_id=other_fixture.principal.principal_id,
        email="other@example.test",
        display_name="Other project owner",
        tenant_id=other_fixture.tenant,
    )
    with w.as_viewer() as viewer:
        old, _ = copy_selected_table(
            viewer.session, viewer.table, w.user, display_name="Committed receipt"
        )
        old_id = old.id
        viewer.session.commit()
    with Session(w.owner_engine) as locker:
        locker.execute(
            text("DELETE FROM lodge_private.table_copy_publications WHERE target_id<>:id"),
            {"id": old_id},
        )
        locker.commit()
        assert (
            locker.scalar(
                text(
                    "SELECT target_id FROM lodge_private.table_copy_publications "
                    "WHERE target_id=:id FOR UPDATE"
                ),
                {"id": old_id},
            )
            == old_id
        )
        with other.as_viewer() as viewer:
            viewer.session.execute(text("SET LOCAL lock_timeout='300ms'"))
            copied, _ = copy_selected_table(
                viewer.session, viewer.table, user, display_name="Independent project copy"
            )
            assert copied.project_id == other_fixture.project != w.f.project
            assert copied.row_count == 10
            viewer.session.commit()
        locker.rollback()


@pytest.mark.parametrize("ownership", ["promoted", "membership-only", "sibling"])
def test_actual_runtime_fork_uses_copy_merged_main_ownership(copied_world, monkeypatch, ownership):
    import pandas as pd

    from backend.config import settings
    from backend.core.tables.access.selected_stream import open_governed_table_selection
    from backend.core.tables.ingestion.branching import visible_table_or_none
    from backend.core.tables.ingestion.core import create_table_from_dataframe
    from backend.models.projects.projects import Project
    from backend.modules.project_branches.merge_entries import MergeCommitEntry
    from backend.modules.project_branches.merge_resources import promote_change
    from backend.tests.support.main_membership import join_main

    w = copied_world
    original = _branch(w, "Original table branch")
    destination = _branch(w, "Destination table branch")
    monkeypatch.setattr(settings, "new_table_storage_format", w.storage_format)
    with (
        system(monkeypatch),
        selected_branch_scope(original.id),
        Session(w.owner_engine) as session,
    ):
        source = create_table_from_dataframe(
            session, w.f.project, "Branch authored source", pd.DataFrame({"value": [1, 2, 3]})
        )
        session.commit()
        source_id = source.id
        if ownership != "sibling":
            with selected_branch_scope(None):
                project = session.get(Project, w.f.project)
                branch = session.get(type(original), original.id)
                join_main(session, project, branch)
                session.commit()
        if ownership == "promoted":
            session.info["allow_project_branch_promotion"] = True
            try:
                promote_change(
                    session,
                    branch,
                    MergeCommitEntry(
                        id=uuid.uuid4(), resource_kind="datatable", resource_id=source_id,
                        logical_resource_id=source_id, display_name="Branch authored source",
                        change_type="created", fingerprint="authored-source",
                    ),
                )
                session.commit()
            finally:
                session.info.pop("allow_project_branch_promotion", None)
        assert session.scalar(
            text("SELECT project_branch_id IS NULL FROM data_tables WHERE id=:id"),
            {"id": source_id},
        ) == (ownership == "promoted")
    with selected_branch_scope(destination.id), w.as_viewer() as viewer:
        if ownership == "promoted":
            source = visible_table_or_none(viewer.session, source_id)
            assert source is not None
            working = require_branch_owned_table(viewer.session, destination, source, action="edit")
            assert working.project_branch_id == destination.id
            with open_governed_table_selection(viewer.session, working, w.user) as stream:
                values = [v for batch in stream for v in batch.values.column("value").to_pylist()]
            assert values == [1, 2, 3]
            viewer.session.commit()
        else:
            assert visible_table_or_none(viewer.session, source_id) is None
            with selected_branch_scope(original.id):
                source = visible_table_or_none(viewer.session, source_id)
                assert source is not None
            with pytest.raises(ValueError, match="belongs to another project branch"):
                require_branch_owned_table(viewer.session, destination, source, action="edit")
            viewer.session.rollback()


@contextmanager
def _write_floor_gate(w):
    """Compose the actual receiver with an operation gate on real DML."""
    relations = (
        "data_tables",
        "data_table_transactions",
        "data_table_files",
        "data_table_branches",
        "data_table_stats",
    )
    with Session(w.owner_engine) as session:
        session.execute(
            text("""
            CREATE FUNCTION public.test_branch_write_floor() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
            DECLARE item jsonb:=CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
                target uuid; project uuid;
            BEGIN
                target:=CASE WHEN TG_TABLE_NAME='data_tables' THEN (item->>'id')::uuid
                    ELSE (item->>'datatable_id')::uuid END;
                SELECT project_id INTO project FROM public.data_tables WHERE id=target;
                IF project IS NOT NULL AND EXISTS(SELECT 1 FROM lodge_denied_access_operations(
                    project,'datatable',ARRAY[target],'write') WHERE property_name='')
                    AND NOT lodge_private.table_copy_write_allowed(project,target,TG_TABLE_NAME,
                        CASE WHEN TG_OP='INSERT' THEN NULL ELSE to_jsonb(OLD) END,
                        CASE WHEN TG_OP='DELETE' THEN NULL ELSE to_jsonb(NEW) END) THEN
                    RAISE EXCEPTION 'Current write floor refused' USING ERRCODE='42501';
                END IF;
                IF TG_OP='DELETE' THEN RETURN OLD; END IF;
                RETURN NEW;
            END $$
        """)
        )
        for relation in relations:
            session.execute(
                text(
                    f"CREATE TRIGGER branch_write_floor_test BEFORE INSERT OR UPDATE OR DELETE "
                    f"ON public.{relation} FOR EACH ROW "
                    "EXECUTE FUNCTION public.test_branch_write_floor()"
                )
            )
        session.commit()
    try:
        yield
    finally:
        with Session(w.owner_engine) as session:
            for relation in relations:
                session.execute(text(f"DROP TRIGGER branch_write_floor_test ON public.{relation}"))
            session.execute(text("DROP FUNCTION public.test_branch_write_floor()"))
            session.commit()


def test_exact_fork_precedes_dml_and_does_not_bypass_an_inherited_write_only_floor(
    copied_world, monkeypatch
):
    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.modules.permissions.data_access.vocabulary import ensure_key

    w = copied_world
    branch = _branch(w)
    with system(monkeypatch), Session(w.owner_engine) as session:
        key = ensure_key(session, w.f.project, w.f.dimension, "write-only", name="Write only")
        required = intern_requirements(
            session,
            w.f.project,
            AccessRequirements(frozenset({ScopeRequirement(w.f.dimension, frozenset({key}))})),
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,"
                "target_id,operation,property_name,source_kind,source_id,tuple_id) "
                "VALUES(:p,'datatable',:s,'write','','steward',:s,:t)"
            ),
            {"p": w.f.project, "s": w.table_id, "t": required},
        )
        session.commit()
    with _write_floor_gate(w):
        with selected_branch_scope(branch.id), w.as_viewer() as viewer:
            from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor

            with pytest.raises(CompleteCopyRefused):
                ReadGovernor.for_complete_copy(viewer.session, viewer.table)
            assert viewer.session.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM lodge_denied_access_operations("
                    ":p,'datatable',ARRAY[CAST(:s AS uuid)],'write') WHERE property_name='')"
                ),
                {"p": w.f.project, "s": w.table_id},
            )
            working = require_branch_owned_table(
                viewer.session, branch, viewer.table, action="edit"
            )
            working_id = working.id
            assert working.row_count == 10
            with pytest.raises(DBAPIError) as error, viewer.session.begin_nested():
                viewer.session.execute(
                    text("UPDATE data_tables SET row_count=999 WHERE id=:id"), {"id": working.id}
                )
            assert error.value.orig.pgcode == "42501"
            viewer.session.commit()
    with Session(w.owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT row_count FROM data_tables WHERE id=:id"), {"id": working_id}
            )
            == 10
        )


def test_physical_complete_fork_refuses_hidden_rows_instead_of_dropping_them(copied_world):
    from backend.core.tables.access.governor import CompleteCopyRefused

    w = copied_world
    branch = _branch(w)
    w.grant(w.f.first)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        with pytest.raises(CompleteCopyRefused):
            require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
        viewer.session.rollback()
    with Session(w.owner_engine) as session:
        assert not session.scalar(
            text("SELECT EXISTS(SELECT 1 FROM data_tables WHERE project_branch_id=:b)"),
            {"b": branch.id},
        )


@pytest.mark.parametrize("failure", ["missing-proof", "cancelled"])
def test_incomplete_or_cancelled_fork_rolls_back_every_new_output(
    copied_world, monkeypatch, iceberg_catalog, failure
):
    from pyiceberg.io import load_file_io

    w = copied_world
    branch = _branch(w)
    objects = []
    destinations = []

    def incomplete(session, source, destination, *args):
        destinations.append(destination.id)
        with Session(w.owner_engine) as observer:
            objects.extend(
                observer.execute(
                    text(
                        "SELECT object_key,storage_kind FROM lodge_private.table_storage_objects "
                        "WHERE producer_table_id=:id AND allocation_id IS NOT NULL"
                    ),
                    {"id": destination.id},
                )
                .mappings()
                .all()
            )
        if failure == "cancelled":
            raise InterruptedError("Cancelled")

    monkeypatch.setattr(branch_snapshot, "finish_branch_copy", incomplete)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        if failure == "missing-proof":
            require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
            with pytest.raises(DBAPIError) as error:
                viewer.session.commit()
            assert error.value.orig.pgcode == "42501"
        else:
            with pytest.raises(InterruptedError):
                require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
        viewer.session.rollback()
    assert destinations and objects
    with Session(w.owner_engine) as observer:
        assert not observer.scalar(
            text("SELECT EXISTS(SELECT 1 FROM data_tables WHERE id=:id)"), {"id": destinations[0]}
        )
    for obj in objects:
        if obj["storage_kind"] == "parquet":
            assert not get_object_storage().exists(obj["object_key"])
        else:
            assert (
                not load_file_io(properties=iceberg_catalog.properties, location=obj["object_key"])
                .new_input(obj["object_key"])
                .exists()
            )


@pytest.mark.parametrize("changed", ["actor", "source_head"])
def test_commit_rechecks_the_actual_actor_and_source_after_complete_row_proof(
    copied_world, monkeypatch, changed
):
    from backend.tests.support.database_roles import owner_role

    w = copied_world
    branch = _branch(w)
    complete = branch_snapshot.finish_branch_copy
    destinations = []
    with Session(w.owner_engine) as observer:
        original_head = observer.scalar(
            text("SELECT live_transaction_id FROM data_tables WHERE id=:id"), {"id": w.table_id}
        )

    def invalidate(session, source, destination, *args):
        complete(session, source, destination, *args)
        destinations.append(destination.id)
        with owner_role(session):
            if changed == "actor":
                session.execute(
                    text("UPDATE users SET is_active=false WHERE id=:id"),
                    {"id": uuid.UUID(w.f.principal.principal_id)},
                )
            else:
                session.execute(
                    text("UPDATE data_tables SET live_transaction_id=NULL WHERE id=:id"),
                    {"id": source.id},
                )

    monkeypatch.setattr(branch_snapshot, "finish_branch_copy", invalidate)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
        with pytest.raises(DBAPIError) as error:
            viewer.session.commit()
        assert error.value.orig.pgcode == "42501"
        viewer.session.rollback()
    with Session(w.owner_engine) as observer:
        assert (
            observer.scalar(
                text("SELECT live_transaction_id FROM data_tables WHERE id=:id"), {"id": w.table_id}
            )
            == original_head
        )
        assert not observer.scalar(
            text("SELECT EXISTS(SELECT 1 FROM data_tables WHERE id=:id)"),
            {"id": destinations[0]},
        )


@pytest.mark.parametrize(
    "changed",
    [
        "source_head",
        "source_manifest",
        "allocation",
        "actor",
        "tenant",
        "destination",
        "after",
        "parent",
        "schema",
        "key",
    ],
)
def test_valid_signed_branch_publication_cannot_change_its_exact_bindings(
    copied_world, monkeypatch, changed
):
    w = copied_world
    branch = _branch(w)
    call = branch_copies._call

    def altered(session, source, destination, claims, body):
        if claims.get("operation") == "publish":
            claims, body = copy.deepcopy(claims), copy.deepcopy(body)
            if changed in {"source_head", "allocation", "actor", "tenant", "destination"}:
                claims[changed] = str(uuid.uuid4())
            elif changed == "source_manifest":
                claims[changed] = "f" * 64
            elif changed == "after":
                body["after"]["row_count"] += 1
            elif changed == "parent":
                body["transaction"]["parent_transaction_id"] = str(uuid.uuid4())
            elif changed == "schema":
                body["transaction"]["schema_snapshot"] = []
            else:
                body["artifacts"][0]["key"] += ".foreign"
        return call(session, source, destination, claims, body)

    monkeypatch.setattr(branch_copies, "_call", altered)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        with pytest.raises(branch_copies.BranchCopyUnavailable):
            require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
        viewer.session.rollback()
