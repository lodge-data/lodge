from typing import Any


def normalize_legacy_agent_config(config: dict[str, Any]) -> dict[str, Any]:
    """Remove obsolete presentation fields from executable agent-node config."""

    normalized = dict(config or {})
    output_role = normalized.pop("output_role", None)
    if output_role not in (None, "") and "row_output_role" not in normalized:
        normalized["row_output_role"] = output_role
    for key in (
        "conversation_mode",
        "delivery_instruction",
        "output_asset_kind",
        "output_format",
    ):
        normalized.pop(key, None)
    return normalized
