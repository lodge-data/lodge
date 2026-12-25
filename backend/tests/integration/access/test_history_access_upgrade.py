"""Online history projection preserves evidence across interruption and replay."""

import logging
import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlmodel import Session

from backend.models.assets.versions import AssetVersion
from backend.models.knowledge.entities import Entity
from backend.tests.integration.branches.test_branch_data_access_inheritance import _migration_config
from backend.tests.integration.branches.test_history_branch_promotion import (
    _cleanup_operation,
    _operation_snapshot,
)
from backend.tests.integration.access.test_history_data_access_inheritance import (
    _capture,
    _classify,
    _grant,
    _read,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, insert_at_revision


@at_access_revision("0689")
def test_history_enforcement_cannot_be_downgraded_with_classified_payloads(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    config = _migration_config(owner_engine)
    # Exercise the history revision's guard even when later revisions have
    # their own independent downgrade protections.
    command.downgrade(config, "0689")
    try:
        source, version, _ = _capture(owner_engine, f, classified=True, historical=True)
        with pytest.raises(RuntimeError, match="cannot deactivate history access"):
            command.downgrade(config, "0688")
    finally:
        command.upgrade(config, "head")
    assert _read(engine, f, source, version) == (False, None)


@at_access_revision("0688")
def test_interrupted_history_upgrade_resumes_and_tracks_live_policy_changes(
    engine, owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    config = _migration_config(owner_engine)
    command.downgrade(config, "0688")
    original_info = logging.Logger.info
    expected = {"text": "Complete legacy value ☃", "values": list(range(100))}
    orphan = uuid.uuid4()
    graph_run = graph_operation = None
    try:
        with Session(owner_engine) as session:
            sources = [
                Entity(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    entity_type="record",
                    canonical_name=f"Legacy source {number}",
                )
                for number in range(501)
            ]
            for source in sources:
                insert_at_revision(session, source)
            session.add_all(
                [
                    AssetVersion(
                        asset_kind="entity",
                        asset_id=source.id,
                        version_number=1,
                        snapshot=expected,
                        tenant_id=f.tenant,
                    )
                    for source in sources
                ]
            )
            session.add(
                AssetVersion(
                    id=orphan,
                    asset_kind="entity",
                    asset_id=uuid.uuid4(),
                    version_number=1,
                    snapshot=expected,
                    tenant_id=f.tenant,
                )
            )
            extra = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Legacy graph input",
            )
            insert_at_revision(session, extra)
            graph_original, graph_target = extra.id, sources[0].id
            session.commit()
        graph_run, graph_operation, graph_snapshot, graph_encoded = _operation_snapshot(
            owner_engine, f, graph_target, graph_original
        )

        def interrupt(logger, message, *args, **kwargs):
            if message == "Projected %s history rows in %s" and args[1] == "asset_versions":
                raise RuntimeError("controlled history migration interruption")
            return original_info(logger, message, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(logging.Logger, "info", interrupt)
            with pytest.raises(RuntimeError, match="controlled history migration interruption"):
                command.upgrade(config, "0689")
        with owner_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0688"
            pending = connection.execute(
                text(
                    "SELECT id,asset_id FROM asset_versions WHERE access_parent_resolved IS NULL "
                    "AND id <> :orphan LIMIT 1"
                ),
                {"orphan": orphan},
            ).one()
        # Nothing is classified yet, so unprojected history reads exactly as it
        # did before the upgrade; the first classification below hides it.
        assert _read(engine, f, pending.asset_id, pending.id) == (True, expected)
        graph_current = uuid.uuid4()
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM entity_search_terms WHERE entity_id=:id"), {"id": graph_original}
            )
            connection.execute(
                text("UPDATE entities SET id=:current WHERE id=:old"),
                {"current": graph_current, "old": graph_original},
            )
        _classify(owner_engine, f, graph_current, restricted=True)
        _classify(owner_engine, f, pending.asset_id, restricted=True)
        _classify(owner_engine, f, pending.asset_id, restricted=False)
        command.upgrade(config, "0689")
        assert _read(engine, f, pending.asset_id, pending.id) == (True, None)
        with owner_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0689"
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM asset_versions WHERE access_parent_resolved IS NULL")
                )
                == 0
            )
            assert (
                connection.scalar(
                    text("SELECT snapshot FROM asset_versions WHERE id=:id"), {"id": orphan}
                )
                == expected
            )
            assert (
                connection.scalar(
                    text("SELECT access_parent_resolved FROM asset_versions WHERE id=:id"),
                    {"id": orphan},
                )
                is False
            )
        with owner_engine.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT source_id,access_source_id,source_resolved "
                    "FROM lodge_private.history_graph_inputs WHERE snapshot_id=:id"
                ),
                {"id": graph_snapshot},
            ).one() == (graph_original, graph_current, True)
        _grant(owner_engine, f, uuid.uuid4(), allowed=True)
        from backend.core.middleware.principal_context import principal_scope
        from backend.core.middleware.tenant_context import tenant_scope

        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert (
                session.scalar(
                    text("SELECT snapshot FROM ontology_operation_input_snapshots WHERE id=:id"),
                    {"id": graph_snapshot},
                )
                == graph_encoded
            )
    finally:
        command.upgrade(config, "head")
        if graph_run is not None:
            _cleanup_operation(owner_engine, graph_run, graph_operation)
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM asset_versions WHERE id=:id"), {"id": orphan})
