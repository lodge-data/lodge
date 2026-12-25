"""Cross-project links can be installed, rolled back, and installed again."""

import uuid

import pytest
from alembic import command
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlmodel import Session

from backend.migrations import cross_project_links as links
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.tests.support.historical_access import at_access_revision, migration_config

FUNCTIONS = (
    *links.DEFINER_FUNCTIONS,
    *links.POLICY_FUNCTIONS,
    links.TYPE_CHECK_FUNCTION,
    links.STAMP_FUNCTION,
    links.NODE_STAMP_FUNCTION,
    links.CHILD_REGISTER_FUNCTION,
)


def _functions(owner_engine):
    with owner_engine.connect() as connection:
        return {
            name: connection.scalar(
                text("SELECT pg_get_functiondef(to_regprocedure(:name))"), {"name": name}
            )
            for name in FUNCTIONS
        }


def _definers_are_not_public(owner_engine) -> None:
    """Each definer function runs for the runtime role only, never for PUBLIC."""

    with owner_engine.connect() as connection:
        for name in links.DEFINER_FUNCTIONS:
            public = connection.scalar(
                text(
                    "SELECT count(*) FROM pg_proc p, aclexplode(p.proacl) acl "
                    "WHERE p.oid = to_regprocedure(:name) AND acl.grantee = 0"
                ),
                {"name": name},
            )
            assert public == 0, name
            assert connection.scalar(
                text("SELECT has_function_privilege('lodge_app', :name, 'EXECUTE')"),
                {"name": name},
            ), name


def _contribution_indexes(owner_engine) -> dict[str, bool]:
    """Valid indexes of the covering swap, by name: whether they cover the endpoints."""

    names = [
        name
        for replaced, (replacement, *_) in links.COVERING_SWAPS.items()
        for name in (replaced, replacement)
    ]
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname, pg_get_indexdef(i.indexrelid) FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname = ANY(:names) AND i.indisvalid"
            ),
            {"names": names},
        ).all()
    return {name: "from_entity_id, to_entity_id)" in definition for name, definition in rows}


def _expected_indexes(*, restore: bool) -> dict[str, bool]:
    return {
        (replaced if restore else replacement): not restore
        for replaced, (replacement, *_) in links.COVERING_SWAPS.items()
    }


def _guard_fires_on(owner_engine) -> str:
    with owner_engine.connect() as connection:
        return connection.scalar(
            text(
                "SELECT pg_get_triggerdef(oid) FROM pg_trigger "
                "WHERE tgname = 'lodge_record_access' AND tgrelid = CAST(:table AS regclass)"
            ),
            {"table": links.PROJECTION_EDGES},
        )


def _manifest_columns(owner_engine) -> dict[str, list[str]]:
    with owner_engine.connect() as connection:
        return dict(
            connection.execute(
                text(
                    "SELECT label, columns FROM lodge_private.admin_export_manifest "
                    "WHERE mode = 'tenant' AND label IN "
                    "('entity_relationships', 'relationship_type_definitions')"
                )
            ).all()
        )


def _assertions_unpoliced(owner_engine) -> None:
    with owner_engine.connect() as connection:
        assert not connection.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid = CAST(:t AS regclass)"),
            {"t": "public.tabular_relationship_assertions"},
        )


def _resume_swap(owner_engine) -> None:
    """A run stopped after the builds, before the drops, finishes on the next attempt."""

    with owner_engine.connect() as connection:
        for replaced, (_, old, _) in links.COVERING_SWAPS.items():
            connection.execute(
                text(f"CREATE INDEX IF NOT EXISTS {replaced} ON {links.CONTRIBUTIONS} {old}")
            )
        connection.commit()
        context = MigrationContext.configure(connection)
        with Operations.context(context), context.begin_transaction():
            links.swap_covering_indexes(restore=False)


@at_access_revision("0839_field_source_projection")
def test_cross_project_link_migration_round_trip(owner_engine, access_fixture):
    config = migration_config(owner_engine)
    assert all(value is None for value in _functions(owner_engine).values())

    command.upgrade(config, "0840_cross_project_links")
    installed = _functions(owner_engine)
    assert all(installed.values())
    with (
        owner_engine.connect() as connection,
        Operations.context(MigrationContext.configure(connection)),
    ):
        existing = connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"),
            {"name": links.GRAPH_COMPLETE},
        )
        assert links.graph_complete_definition(restore=False) == existing
    _definers_are_not_public(owner_engine)
    assert _contribution_indexes(owner_engine) == _expected_indexes(restore=False)
    _assertions_unpoliced(owner_engine)
    _resume_swap(owner_engine)
    assert _contribution_indexes(owner_engine) == _expected_indexes(restore=False)

    assert f"UPDATE OF {links.GUARD_STAMPED_COLUMNS} ON" in _guard_fires_on(owner_engine)
    manifest = _manifest_columns(owner_engine)
    assert "to_entity_project_id" in manifest["entity_relationships"]

    command.downgrade(config, "0839_field_source_projection")
    assert all(value is None for value in _functions(owner_engine).values())
    assert _contribution_indexes(owner_engine) == _expected_indexes(restore=True)
    assert f"UPDATE OF {links.GUARD_TRIGGER_COLUMNS} ON" in _guard_fires_on(owner_engine)
    _assertions_unpoliced(owner_engine)

    command.upgrade(config, "0840_cross_project_links")
    assert _functions(owner_engine) == installed
    assert _manifest_columns(owner_engine) == manifest
    assert _contribution_indexes(owner_engine) == _expected_indexes(restore=False)

    with Session(owner_engine) as session:
        owner = Project(
            name="Foreign run owner",
            tenant_id=access_fixture.tenant,
            owner_id=uuid.UUID(access_fixture.principal.principal_id),
        )
        session.add(owner)
        session.flush()
        local = Entity(
            project_id=access_fixture.project,
            tenant_id=access_fixture.tenant,
            entity_type="test",
            canonical_name="Local",
        )
        foreign = Entity(
            project_id=owner.id,
            tenant_id=access_fixture.tenant,
            entity_type="test",
            canonical_name="Foreign",
        )
        session.add_all([local, foreign])
        session.flush()
        run = OntologyProjectionRun(
            project_id=access_fixture.project,
            tenant_id=access_fixture.tenant,
            source_asset_kind="entity",
            source_asset_id=local.id,
            trigger_kind="manual_relationship_create",
            projector_id="test",
            write_scope="test",
            metadata_json={"from_entity_id": str(local.id), "to_entity_id": str(foreign.id)},
        )
        session.add(run)
        session.commit()
        run_id = run.id
        local_id, foreign_id = local.id, foreign.id

    with pytest.raises(RuntimeError, match="cross-project manual run"):
        command.downgrade(config, "0839_field_source_projection")

    with Session(owner_engine) as session:
        session.delete(session.get(OntologyProjectionRun, run_id))
        contribution = OntologyRelationshipContribution(
            project_id=access_fixture.project,
            tenant_id=access_fixture.tenant,
            source_asset_kind="document",
            source_asset_id=uuid.uuid4(),
            contribution_key=str(uuid.uuid4()),
            relationship_type="matches",
            from_entity_id=local_id,
            to_entity_id=foreign_id,
        )
        session.add(contribution)
        session.commit()
        contribution_id = contribution.id

    with pytest.raises(RuntimeError, match="1 child record"):
        command.downgrade(config, "0839_field_source_projection")

    with Session(owner_engine) as session:
        session.delete(session.get(OntologyRelationshipContribution, contribution_id))
        session.commit()
    command.downgrade(config, "0839_field_source_projection")
    assert all(value is None for value in _functions(owner_engine).values())
