"""Shape validation for an entity type's operational state model.

``operational_config`` declares the lifecycle an operational object moves
through: its states, the initial state, and per-state dwell thresholds.
"""

from __future__ import annotations

import re
from typing import Any

from backend.modules.ontology.entity_types.validation import (
    PROPERTY_NAME_RE,
    InvalidPropertyError,
)
from backend.modules.ontology.operations.dwell import DWELL_THRESHOLD_KEYS

HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def validate_operational_config(config: dict[str, Any]) -> None:
    """Validate the operational state model stored on an entity type."""

    if not isinstance(config, dict):
        raise InvalidPropertyError("operational_config must be an object")
    enabled = config.get("enabled", False)
    if not isinstance(enabled, bool):
        raise InvalidPropertyError("operational_config.enabled must be bool")
    states = config.get("states", [])
    if states is None:
        states = []
    if not isinstance(states, list):
        raise InvalidPropertyError("operational_config.states must be a list")
    seen: set[str] = set()
    for idx, raw_state in enumerate(states):
        name: object
        if isinstance(raw_state, str):
            name = raw_state
        elif isinstance(raw_state, dict):
            name = raw_state.get("name")
            display_name = raw_state.get("display_name")
            if display_name is not None and not isinstance(display_name, str):
                raise InvalidPropertyError(
                    f"operational_config.states[{idx}].display_name must be a string"
                )
            description = raw_state.get("description")
            if description is not None and (
                not isinstance(description, str) or len(description) > 512
            ):
                raise InvalidPropertyError(
                    f"operational_config.states[{idx}].description must be a string ≤ 512 chars"
                )
            icon = raw_state.get("icon")
            if icon is not None and (not isinstance(icon, str) or len(icon) > 64):
                raise InvalidPropertyError(
                    f"operational_config.states[{idx}].icon must be a string ≤ 64 chars"
                )
            color = raw_state.get("color")
            if color is not None and (not isinstance(color, str) or not HEX_COLOR_RE.match(color)):
                raise InvalidPropertyError(
                    f"operational_config.states[{idx}].color must be a hex color"
                )
            terminal = raw_state.get("terminal")
            if terminal is not None and not isinstance(terminal, bool):
                raise InvalidPropertyError(
                    f"operational_config.states[{idx}].terminal must be bool"
                )
            # How long is too long IN THIS STATE. Per state rather than per
            # type because the question is meaningless otherwise: three days in
            # ``in_transit`` is a shipment behaving as intended, and three days
            # in ``quarantined`` is the reason somebody bought the product.
            # Absent means the defaults in ``operations/dwell`` apply.
            dwell_thresholds = raw_state.get("dwell_thresholds")
            if dwell_thresholds is not None:
                if not isinstance(dwell_thresholds, dict):
                    raise InvalidPropertyError(
                        f"operational_config.states[{idx}].dwell_thresholds must be an object"
                    )
                unknown = set(dwell_thresholds) - set(DWELL_THRESHOLD_KEYS)
                if unknown:
                    raise InvalidPropertyError(
                        f"operational_config.states[{idx}].dwell_thresholds has "
                        f"unknown bands {sorted(unknown)}; expected "
                        f"{sorted(DWELL_THRESHOLD_KEYS)}"
                    )
                for band, seconds in dwell_thresholds.items():
                    if not isinstance(seconds, int) or isinstance(seconds, bool):
                        raise InvalidPropertyError(
                            f"operational_config.states[{idx}].dwell_thresholds"
                            f".{band} must be an integer number of seconds"
                        )
                    if seconds < 0:
                        raise InvalidPropertyError(
                            f"operational_config.states[{idx}].dwell_thresholds"
                            f".{band} must not be negative"
                        )
                # Ordered, because the bands are ordered. Edges that go
                # backwards would let an object read as ``stuck`` before it
                # ever read as ``stale``, which is not a threshold anyone
                # meant to declare.
                ordered = [
                    dwell_thresholds[band]
                    for band in ("steady", "stale", "stuck")
                    if band in dwell_thresholds
                ]
                if ordered != sorted(ordered):
                    raise InvalidPropertyError(
                        f"operational_config.states[{idx}].dwell_thresholds must "
                        "increase from steady through stale to stuck"
                    )
        else:
            raise InvalidPropertyError(
                f"operational_config.states[{idx}] must be a string or object"
            )
        if not isinstance(name, str) or not PROPERTY_NAME_RE.match(name):
            raise InvalidPropertyError(
                f"operational_config.states[{idx}].name must match {PROPERTY_NAME_RE.pattern}"
            )
        if name in seen:
            raise InvalidPropertyError(f"operational_config state {name!r} is duplicated")
        seen.add(name)
    if enabled and not seen:
        raise InvalidPropertyError("operational_config.enabled requires at least one state")
    initial_state = config.get("initial_state")
    if initial_state is not None:
        if not isinstance(initial_state, str):
            raise InvalidPropertyError("operational_config.initial_state must be a string")
        if initial_state not in seen:
            raise InvalidPropertyError(
                "operational_config.initial_state must reference a declared state"
            )
