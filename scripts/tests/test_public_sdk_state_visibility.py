"""Generated native clients retain withheld states and their enum metadata."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(("state", "visibility"), [(None, "withheld"), ("settled", "accessible")])
def test_python_sdk_round_trips_operational_state_without_fabrication(
    monkeypatch, state, visibility
):
    monkeypatch.syspath_prepend(str(ROOT / "sdks/generated/python"))
    from lodge_api_client.models import RuntimeObjectRead, RuntimeObjectReadStateVisibility

    payload = {
        "id": "22222222-2222-4222-8222-222222222222",
        "canonical_name": "Schedule",
        "entity_type": "schedule",
        "entity_type_display_name": "Schedule",
        "created_at": "2026-10-24T12:00:00Z",
        "updated_at": "2026-10-24T12:00:00Z",
        "state": state,
        "state_visibility": visibility,
        "state_display_name": "Unavailable" if state is None else "Settled",
        "state_context": {},
    }
    parsed = RuntimeObjectRead.from_dict(payload)
    assert parsed.state == state
    assert parsed.state_visibility is RuntimeObjectReadStateVisibility(visibility)
    encoded = parsed.to_dict()
    assert encoded["state"] == state
    assert encoded["state_visibility"] == visibility
    assert encoded["state_context"] == {}
