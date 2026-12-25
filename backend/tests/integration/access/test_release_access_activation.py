"""A live runtime can prepare access schema before enforcement is activated."""

import uuid
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend import app_database
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.migrations.release import preparation_target
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, insert_at_revision


@at_access_revision("0680")
def test_runtime_startup_prepares_before_enforcement_activation(
    owner_engine: Engine,
    engine: Engine,
    access_fixture: AccessFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = owner_engine.url.render_as_string(hide_password=False)
    monkeypatch.setattr(app_database, "owner_database_url", lambda: url)
    monkeypatch.setattr(app_database, "settings", SimpleNamespace(debug=False))
    config = Config("backend/alembic.ini")
    config.set_main_option("script_location", "backend/migrations")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=access_fixture.project,
            tenant_id=access_fixture.tenant,
            entity_type="record",
            canonical_name="Serving during schema preparation",
        )
        insert_at_revision(session, entity)
        session.commit()
        entity_id = entity.id
    try:
        command.downgrade(config, "0680")
        app_database.run_migrations()
        assert preparation_target(config) == "0686"
        with principal_scope(None), tenant_scope(None), engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": entity_id})
                == entity_id
            )
        with owner_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0686"
            assert connection.scalar(
                text(
                    "SELECT indisvalid FROM pg_index "
                    "WHERE indexrelid='ix_entities_access_tuple'::regclass"
                )
            )
        app_database.run_migrations()
        assert preparation_target(config) == "0686"
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                    "VALUES (:id, :tenant, :project, 'scope', 'team', 'Team')"
                ),
                {
                    "id": access_fixture.dimension,
                    "tenant": access_fixture.tenant,
                    "project": access_fixture.project,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
                    "VALUES (:id, :tenant, :project, :dimension, 'first', 'First')"
                ),
                {
                    "id": access_fixture.first,
                    "tenant": access_fixture.tenant,
                    "project": access_fixture.project,
                    "dimension": access_fixture.dimension,
                },
            )
        requirement = AccessRequirements(
            frozenset(
                {ScopeRequirement(access_fixture.dimension, frozenset({access_fixture.first}))}
            )
        )
        with Session(owner_engine) as session:
            with pytest.raises(DBAPIError, match="record enforcement is not active"):
                intern_requirements(session, access_fixture.project, requirement)
            session.rollback()
        command.upgrade(config, "head")
        assert preparation_target(config) == "head"
        with Session(owner_engine) as session:
            assert intern_requirements(session, access_fixture.project, requirement) is not None
            session.commit()
        with principal_scope(None), tenant_scope(None), engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": entity_id})
                is None
            )
        with (
            principal_scope(access_fixture.principal),
            tenant_scope(access_fixture.tenant),
            engine.connect() as connection,
        ):
            assert (
                connection.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": entity_id})
                == entity_id
            )
        collection = "activation_probe_" + uuid.uuid4().hex
        with owner_engine.begin() as connection:
            connection.execute(
                text("SELECT lodge_ensure_vector_collection(:name, 3, 3)"), {"name": collection}
            )
            assert connection.scalar(
                text("SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass(:name)"),
                {"name": collection},
            )
            connection.execute(text(f'DROP TABLE "{collection}"'))
            connection.execute(
                text("DELETE FROM vector_access_collections WHERE table_name=:name"),
                {"name": collection},
            )
    finally:
        command.upgrade(config, "head")


@at_access_revision("0687")
def test_activation_cannot_be_undone_while_access_requirements_exist(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    with Session(owner_engine) as session:
        intern_requirements(
            session,
            access_fixture.project,
            AccessRequirements(
                frozenset(
                    {ScopeRequirement(access_fixture.dimension, frozenset({access_fixture.first}))}
                )
            ),
        )
        session.commit()
    config = Config("backend/alembic.ini")
    config.set_main_option("script_location", "backend/migrations")
    config.set_main_option(
        "sqlalchemy.url", owner_engine.url.render_as_string(hide_password=False).replace("%", "%%")
    )
    with owner_engine.connect() as connection:
        previous_revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
    with pytest.raises(RuntimeError, match="cannot deactivate"):
        command.downgrade(config, "0686")
    with owner_engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version")) == previous_revision
        )


@pytest.mark.parametrize("starting_revision", ["0690c", "0708"])
@at_access_revision("0690c")
def test_release_prepares_every_candidate_dependency_before_retiring_legacy_storage(
    owner_engine: Engine,
    access_fixture: AccessFixture,
    monkeypatch: pytest.MonkeyPatch,
    starting_revision: str,
) -> None:
    """A candidate API must boot while the previous API still has its tables."""
    from backend.tests.integration.access.test_legacy_access_retirement import OLD_TABLES
    from backend.tests.support.historical_access import migration_config

    config = migration_config(owner_engine)
    command.upgrade(config, starting_revision)
    monkeypatch.setattr(
        app_database,
        "owner_database_url",
        lambda: owner_engine.url.render_as_string(hide_password=False),
    )
    monkeypatch.setattr(app_database, "settings", SimpleNamespace(debug=False))
    prepared = ScriptDirectory.from_config(config).get_revision("0709").down_revision
    assert preparation_target(config) == prepared
    app_database.run_migrations()
    with owner_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == prepared
        assert all(
            connection.scalar(text("SELECT to_regclass(:name)"), {"name": name})
            for name in OLD_TABLES
        )
        for signature in (
            "lodge_project_copy_complete(uuid)",
            "lodge_patch_current_profile(text,text,text)",
            "lodge_admin_export(text,text)",
            "lodge_network_analysis_command(text,text,text)",
            "lodge_capture_pipeline_snapshot(text,text,text)",
            "lodge_model_snapshot_command(text,text,text)",
            "lodge_promote_model_snapshot(text,text)",
            "lodge_model_serving_intent(text,text,text)",
            "lodge_pipeline_staging_snapshot(uuid,uuid,uuid,text)",
            "lodge_pipeline_snapshot_source_evidence(uuid,jsonb)",
        ):
            assert connection.scalar(text("SELECT to_regprocedure(:name)"), {"name": signature})
        for table in (
            "lodge_private.network_analysis_receipts",
            "lodge_private.pipeline_snapshot_evidence",
            "lodge_private.model_snapshot_receipts",
            "lodge_private.model_history_promotions",
            "lodge_private.model_serving_intents",
        ):
            assert connection.scalar(text("SELECT to_regclass(:name)"), {"name": table})
    # A second candidate startup is harmless and must not activate retirement.
    app_database.run_migrations()
    assert preparation_target(config) == prepared
    command.upgrade(config, "head")
    with owner_engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == ScriptDirectory.from_config(config).get_current_head()
        )
        assert not any(
            connection.scalar(text("SELECT to_regclass(:name)"), {"name": name})
            for name in OLD_TABLES
        )
    assert preparation_target(config) == "head"
