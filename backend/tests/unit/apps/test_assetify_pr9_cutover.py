"""Cutover from imperative entity-extraction
actor to sensor-driven ``entities`` @asset firing.

Pins:
- The chunk downstream sensor is registered and matches the
  ``document.chunks.materialized`` verb.
- The sensor targets downstream document assets.
- The ``entities`` @asset declares its real ``document.chunks`` dep.
- The legacy ``process_entity_extraction`` actor is gone.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
import textwrap
import uuid
from contextlib import contextmanager

import pytest
from sqlmodel import col, select

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _ensure_entities_registered():
    """Other unit-test modules clear the asset registry in their
    own autouse fixtures; this one re-registers ``entities`` so
    the registry-shape assertions below have something to read."""
    import backend.modules.asset_graph.sensors.concrete.entities as entity_sensors
    from backend.modules.asset_graph.assets.entities import (
        register_entities_asset,
    )
    from backend.modules.asset_graph.core.registry import _clear_registry
    from backend.modules.asset_graph.sensors import _clear_sensor_registry

    _clear_registry()
    _clear_sensor_registry()
    register_entities_asset()
    importlib.reload(entity_sensors)
    yield
    _clear_registry()
    _clear_sensor_registry()


class TestSensorRegistration:
    def test_scheduler_bootstrap_registers_concrete_sensors(self) -> None:
        """Scheduler startup must import concrete sensors, not only the registry shell."""

        code = textwrap.dedent(
            """
            import backend.workers.scheduler  # noqa: F401
            from backend.modules.asset_graph.sensors import sensors_triggered_by

            targets = sensors_triggered_by({"ontology.tabular.materialized"})
            if "network_graph_projection" not in targets:
                raise SystemExit(f"missing network projection sensor: {targets!r}")
            """
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr or result.stdout

    def test_entity_extraction_sensor_registered(self) -> None:
        # Importing the package triggers @sensor decoration.
        import backend.modules.asset_graph.sensors.concrete  # noqa: F401
        from backend.modules.asset_graph.sensors import sensors_triggered_by

        # The sensor's trigger pattern matches the chunk-ready verb.
        targets = sensors_triggered_by({"document.chunks.materialized"})
        assert "entities" in targets
        assert "document.vectors" in targets

    def test_document_ingested_no_longer_triggers_entities_directly(self) -> None:
        import backend.modules.asset_graph.sensors.concrete  # noqa: F401
        from backend.modules.asset_graph.sensors import sensors_triggered_by

        assert "entities" not in sensors_triggered_by({"document.ingested"})

    def test_other_verbs_do_not_trigger_entities(self) -> None:
        """Make sure the sensor's pattern is tight — random verbs
        should NOT cascade entity extraction. A sensor that
        accidentally matched ``project.created`` (or worse,
        everything) would be a serious cost regression."""
        import backend.modules.asset_graph.sensors.concrete  # noqa: F401
        from backend.modules.asset_graph.sensors import sensors_triggered_by

        for unrelated in (
            "project.created",
            "asset.archived",
            "note.upsert",
            "datatable.schema.drift",
        ):
            targets = sensors_triggered_by({unrelated})
            assert "entities" not in targets, (
                f"verb {unrelated!r} should not trigger entities; "
                "tighten the sensor's trigger glob."
            )


class TestEntitiesAssetDeps:
    def test_entities_depends_on_document_chunks(self) -> None:
        """Entity extraction reads chunk rows, so the graph must
        declare ``document.chunks`` as the data dependency."""
        import backend.modules.asset_graph.assets  # noqa: F401
        from backend.modules.asset_graph import get_asset

        defn = get_asset("entities")
        assert "document.chunks" in defn.deps


class TestActorRemoved:
    def test_process_entity_extraction_actor_gone(self) -> None:
        """Pin the actor removal — re-adding it would create two
        parallel paths firing entity extraction (one from the actor,
        one from the sensor) and double-bill LLM calls."""
        import backend.workers.ingest as ingest

        assert not hasattr(ingest, "process_entity_extraction"), (
            "process_entity_extraction was removed in PR 9 of @assetify. "
            "Re-adding it creates dual dispatch with the sensor; use "
            "_announce_documents_ingested or dispatch_single_asset instead."
        )

    def test_announce_helper_exists(self) -> None:
        """The replacement helper must be present."""
        import backend.workers.ingest as ingest

        assert hasattr(ingest, "_announce_documents_ingested")

    def test_announce_helper_stamps_connector_job_payload(
        self,
        db_session,
        project,
        connector,
        admin_user,
        monkeypatch,
    ) -> None:
        from backend.models.events.domain_events import DomainEvent
        from backend.workers.ingest import _announce_documents_ingested

        document_id = uuid.uuid4()
        job_id = uuid.uuid4()

        @contextmanager
        def _test_session():
            yield db_session

        monkeypatch.setattr("backend.workers.ingest._get_session", _test_session)

        _announce_documents_ingested(
            project.id,
            started_by=admin_user.id,
            document_ids=[document_id],
            ingestion_job_id=job_id,
            connector_id=connector.id,
        )

        event = db_session.exec(
            select(DomainEvent).where(col(DomainEvent.asset_id) == document_id)
        ).one()
        assert event.verb == "document.chunks.materialized"
        assert event.payload["source"] == "ingestion_pipeline"
        assert event.payload["ingestion_job_id"] == str(job_id)
        assert event.payload["connector_id"] == str(connector.id)
