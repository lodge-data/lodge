"""Only the settings a source spec declares travel from a connection to a step."""

from __future__ import annotations

import pytest

from backend.modules.managed_pipelines.validation.connector_config import node_connector_settings

pytestmark = pytest.mark.unit


def test_connection_level_keys_stay_on_the_connection() -> None:
    config = {
        "folder_ids": ["folder-athletics"],
        "drive_id": "",
        "resource_labels": {"folder-athletics": "athletics-demo"},
    }

    assert node_connector_settings("google_drive", config) == {
        "folder_ids": ["folder-athletics"],
        "drive_id": "",
    }


@pytest.mark.parametrize("config", [None, {}])
def test_empty_connection_settings_give_an_empty_step_config(config) -> None:
    assert node_connector_settings("google_drive", config) == {}


def test_unknown_connector_type_carries_nothing() -> None:
    assert node_connector_settings("not-a-connector", {"folder_ids": ["x"]}) == {}
