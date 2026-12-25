"""Settings for the fuzzy-name candidate lane that needs no embedding model.

``canonical_name_normalized`` blocks only names that are identical after
normalisation, so a typo ("Jonathan" / "Jonathon") never becomes a candidate
pair without the ``embedding_ann`` lane. ``name_trigram`` closes that gap with
Postgres ``pg_trgm``: each in-scope entity is paired with at most
``name_trigram_top_k`` neighbours whose canonical names reach
``name_trigram_threshold`` trigram similarity, found through the trigram index
on ``entities.canonical_name``. Candidate volume is therefore O(n * k), and the
work runs in bounded source batches (see ``name_trigram_lane``).
"""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

NAME_TRIGRAM_RULE = "name_trigram"
DEFAULT_NAME_TRIGRAM_THRESHOLD = 0.5
MIN_NAME_TRIGRAM_THRESHOLD = 0.2
DEFAULT_NAME_TRIGRAM_TOP_K = 5
MAX_NAME_TRIGRAM_TOP_K = 50
DEFAULT_NAME_TRIGRAM_BATCH_SIZE = 2_000
MIN_NAME_TRIGRAM_BATCH_SIZE = 100
MAX_NAME_TRIGRAM_BATCH_SIZE = 20_000


def name_trigram_threshold(settings: dict[str, Any] | None) -> float | None:
    """The configured similarity floor, or ``None`` when the lane is off."""

    config = settings or {}
    if NAME_TRIGRAM_RULE not in (config.get("blocking_rules") or []):
        return None
    raw = config.get("name_trigram_threshold")
    return float(DEFAULT_NAME_TRIGRAM_THRESHOLD if raw is None else raw)


def name_trigram_top_k(settings: dict[str, Any]) -> int:
    return int(settings.get("name_trigram_top_k") or DEFAULT_NAME_TRIGRAM_TOP_K)


def name_trigram_batch_size(settings: dict[str, Any]) -> int:
    return int(settings.get("name_trigram_batch_size") or DEFAULT_NAME_TRIGRAM_BATCH_SIZE)


def validate_name_trigram_settings(config: dict[str, Any]) -> None:
    _require_number(
        config.get("name_trigram_threshold"),
        "name_trigram_threshold",
        MIN_NAME_TRIGRAM_THRESHOLD,
        1.0,
    )
    _require_int(config.get("name_trigram_top_k"), "name_trigram_top_k", 1, MAX_NAME_TRIGRAM_TOP_K)
    _require_int(
        config.get("name_trigram_batch_size"),
        "name_trigram_batch_size",
        MIN_NAME_TRIGRAM_BATCH_SIZE,
        MAX_NAME_TRIGRAM_BATCH_SIZE,
    )


def _require_number(value: Any, key: str, low: float, high: float) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise InvalidResolutionContractError(f"{key} must be a number in [{low}, {high}]")


def _require_int(value: Any, key: str, low: int, high: int) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise InvalidResolutionContractError(f"{key} must be an integer in [{low}, {high}]")
