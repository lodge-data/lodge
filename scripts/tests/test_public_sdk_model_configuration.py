"""The canonical generated client retains model update preconditions."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("precondition", [{}, {"expected_config_version": 7}])
def test_python_sdk_preserves_model_configuration_precondition(monkeypatch, precondition):
    monkeypatch.syspath_prepend(str(ROOT / "sdks/generated/python"))
    from lodge_api_client.models import ModelAssetUpdate

    payload = {"description": "Owner's current description", **precondition}
    assert ModelAssetUpdate.from_dict(payload).to_dict() == payload
