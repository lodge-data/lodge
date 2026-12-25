from __future__ import annotations

import pytest

from backend.modules.ontology.entity_types.service import (
    InvalidPropertyError,
    validate_operational_config,
)


def test_operational_config_accepts_structured_state_metadata() -> None:
    validate_operational_config(
        {
            "enabled": True,
            "initial_state": "new",
            "states": [
                {
                    "name": "new",
                    "display_name": "New",
                    "description": "Freshly discovered by crawl.",
                    "color": "#3b82f6",
                    "icon": "sparkles",
                    "terminal": False,
                },
                {
                    "name": "contacted",
                    "display_name": "Contacted",
                    "color": "#16a34a",
                    "terminal": True,
                },
            ],
        }
    )


@pytest.mark.parametrize(
    ("state_patch", "message"),
    [
        ({"description": 7}, "description must be a string"),
        ({"color": "blue"}, "color must be a hex color"),
        ({"icon": "x" * 65}, "icon must be a string"),
        ({"terminal": "yes"}, "terminal must be bool"),
    ],
)
def test_operational_config_rejects_invalid_structured_state_metadata(
    state_patch: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(InvalidPropertyError, match=message):
        validate_operational_config(
            {
                "enabled": True,
                "initial_state": "new",
                "states": [{"name": "new", "display_name": "New", **state_patch}],
            }
        )
