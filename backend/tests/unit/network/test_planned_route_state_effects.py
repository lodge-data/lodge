from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from backend.modules.ontology.route_planning.state_effects import (
    planned_stop_state_effects,
)

START = datetime(2026, 8, 14, 14, 0, tzinfo=timezone.utc)


def test_planned_stop_effect_occurs_after_service_and_is_explicitly_declared() -> None:
    account_id = uuid.uuid4()
    route = {
        "road_backed": True,
        "provider": "OSRM",
        "plan_id": "plan-1",
        "stop_resulting_state": "recovered",
        "stops": [
            {
                "id": str(account_id),
                "arrival_at": (START + timedelta(minutes=10)).isoformat(),
                "departure_at": (START + timedelta(minutes=25)).isoformat(),
            }
        ],
    }

    effects = planned_stop_state_effects(
        route,
        visible_entity_ids={account_id},
        start=START,
        end=START + timedelta(hours=1),
    )

    assert len(effects) == 1
    assert effects[0].entity_id == account_id
    assert effects[0].state == "recovered"
    assert effects[0].entered_at == START + timedelta(minutes=25)


def test_planned_stop_effect_never_invents_state_or_reveals_hidden_stop() -> None:
    account_id = uuid.uuid4()
    base = {
        "road_backed": True,
        "plan_id": "plan-1",
        "stops": [
            {
                "id": str(account_id),
                "departure_at": (START + timedelta(minutes=25)).isoformat(),
            }
        ],
    }

    assert (
        planned_stop_state_effects(
            base,
            visible_entity_ids={account_id},
            start=START,
            end=START + timedelta(hours=1),
        )
        == []
    )
    assert (
        planned_stop_state_effects(
            {**base, "stop_resulting_state": "recovered"},
            visible_entity_ids=set(),
            start=START,
            end=START + timedelta(hours=1),
        )
        == []
    )
