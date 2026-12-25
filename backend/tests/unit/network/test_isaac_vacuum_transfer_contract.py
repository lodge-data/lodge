from __future__ import annotations

import pytest

from integrations.isaac_sim.vacuum_transfer_contract import parse_vacuum_transfer


def _request(**parameters: object) -> dict[str, object]:
    return {
        "protocol_version": "lodge.external-task.v1",
        "task_type": "isaac.vacuum.transfer.v1",
        "roles": {
            "vacuum_tool": [{"entity_id": "tool-1"}],
            "payload": [{"entity_id": "payload-1"}],
            "destination": [{"entity_id": "destination-1"}],
        },
        "parameters": parameters,
    }


def test_contract_selects_exact_role_identities_and_bounded_defaults() -> None:
    command = parse_vacuum_transfer(_request())

    assert command.tool_entity_id == "tool-1"
    assert command.payload_entity_id == "payload-1"
    assert command.destination_entity_id == "destination-1"
    assert command.articulation_settle_frames == 300
    assert command.delivery_tolerance_m == 0.08


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ({"approach_frames": 0}, "approach_frames must be an integer"),
        ({"transfer_frames": 3_601}, "transfer_frames must be an integer"),
        ({"belief_tolerance_m": float("nan")}, "belief_tolerance_m must be between"),
        ({"delivery_tolerance_m": True}, "delivery_tolerance_m must be a number"),
    ],
)
def test_contract_rejects_unbounded_values(parameters: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_vacuum_transfer(_request(**parameters))


def test_contract_requires_one_entity_per_role() -> None:
    request = _request()
    request["roles"]["payload"] = []  # type: ignore[index]

    with pytest.raises(ValueError, match="exactly one payload"):
        parse_vacuum_transfer(request)
