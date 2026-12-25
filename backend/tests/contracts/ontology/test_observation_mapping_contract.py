"""Architecture contract for mapping-owned physical observation effects."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.modules.ontology.geo.live_vehicle_feed import LIVE_VEHICLE_FEED
from backend.modules.ontology.hive.ble_presence import BLE_FEED
from backend.modules.ontology.hive.observations import HIVE_FEED
from backend.modules.ontology.hive.sensors import SENSOR_FEED

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[4]


def _source(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


def test_canonical_mapping_validation_governs_observation_bindings() -> None:
    source = _source("backend/modules/ontology/tabular_mapping/validation/core.py")
    assert "validate_observation_bindings(" in source


def test_shared_ingestion_applies_the_active_mapping_bindings() -> None:
    source = _source("backend/modules/ontology/observations/positional.py")
    assert "mapping = active_mapping(" in source
    assert "apply_observation_bindings(" in source
    assert "mapping=mapping" in source
    assert "mapping.mapping_config =" not in source


def test_identity_corrections_rebuild_through_the_active_mapping() -> None:
    source = _source("backend/modules/ontology/observations/identity_corrections.py")
    assert "commit_upsert(" in source
    assert "materialize_tabular_ontology_mapping(" in source
    assert "apply_observation_bindings(" in source
    assert "session.delete(" not in source
    assert "project_spatial_observations(" not in source


@pytest.mark.parametrize(
    "relative_path",
    [
        "backend/modules/ontology/geo/live_vehicle_feed.py",
        "backend/modules/ontology/hive/ble_presence.py",
        "backend/modules/ontology/hive/observations.py",
        "backend/modules/ontology/hive/sensors.py",
        "backend/modules/machine_intake/feeds.py",
        "backend/modules/machine_intake/ingest.py",
        "backend/modules/machine_intake/window.py",
        "backend/core/connectors/sources/machine_telemetry.py",
        "backend/modules/managed_pipelines/apply_mapping_runtime.py",
    ],
)
def test_feed_adapters_do_not_write_spatial_or_lifecycle_state_directly(
    relative_path: str,
) -> None:
    source = _source(relative_path)
    assert "project_spatial_observations" not in source
    assert "record_state_transition" not in source
    assert "ensure_object_state" not in source


def test_physical_feeds_seed_explicit_mapping_bindings() -> None:
    assert HIVE_FEED.observation_bindings is not None
    assert "spatial" in HIVE_FEED.observation_bindings
    assert SENSOR_FEED.observation_bindings is not None
    assert "spatial" in SENSOR_FEED.observation_bindings
    assert BLE_FEED.observation_bindings is not None
    assert "state" in BLE_FEED.observation_bindings
    assert LIVE_VEHICLE_FEED.observation_bindings is not None
    assert "state" in LIVE_VEHICLE_FEED.observation_bindings


def test_machine_telemetry_reaches_entities_only_through_the_pipeline_mapping_step() -> None:
    # Receiving retains and receipts messages; it writes no table and no entity.
    ingest = _source("backend/modules/machine_intake/ingest.py")
    for forbidden in ("append_observations(", "apply_observation_rows(", "ingest_positional"):
        assert forbidden not in ingest, forbidden
    # A live window appends stream tables and never applies a mapping.
    window = _source("backend/modules/machine_intake/window.py")
    assert "append_observations(" in window
    assert "apply_observation_rows(" not in window
    assert "ingest_positional_observations(" not in window
    # The pipeline step is the one caller that applies a mapping to live rows.
    step = _source("backend/modules/managed_pipelines/apply_mapping_runtime.py")
    assert "apply_observation_rows(" in step and "apply_relationship_rows(" in step
    # Raw SQL on branch-scoped tables escapes the ambient branch scope; the only
    # statements the intake issues itself are the advisory lock and the immutable
    # ledger, which is Main-only.
    for relative_path in (
        "backend/modules/machine_intake/feeds.py",
        "backend/modules/machine_intake/window.py",
        "backend/modules/machine_intake/interpret.py",
        "backend/modules/ontology/observations/relationship_bindings.py",
    ):
        assert not re.search(r"\btext\(", _source(relative_path)), relative_path


def test_the_standalone_intake_source_api_and_its_ontology_writer_are_gone() -> None:
    for retired in (
        "backend/modules/machine_intake/relationships.py",
        "backend/modules/machine_intake/replay.py",
    ):
        assert not (ROOT / retired).exists(), retired
    routes = _source("backend/api/machine_intake/sources.py")
    for retired_route in ('"/sources"', '"/sources/{source_id}"', "/sources/{source_id}/token"):
        assert retired_route not in routes, retired_route
