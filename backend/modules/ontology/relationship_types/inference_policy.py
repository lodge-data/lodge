"""Validation/normalization for a relationship type's inference policy JSON.

The boolean ``RelationshipTypeDefinition.inference_enabled`` controls whether
the projector may run; this module only scopes candidate generation and
model/review behavior for enabled relationship types.
"""

from __future__ import annotations

import re
from typing import Any, Optional

_POLICY_SCHEMA = "lodge.relationship_inference_policy.v1"
_PROPERTY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_ .:-]{0,255}$")
_MAX_FILTERS = 20
_MAX_EVIDENCE_PROPERTIES = 24
_MAX_INSTRUCTIONS_LENGTH = 2000
_MAX_MODEL_LENGTH = 256
#: How a relationship type's edges are inferred. ``agent`` is the model-backed
#: projector over source evidence; ``text_mention`` is deterministic: an edge
#: for every target entity whose name (or alias) appears in one text
#: property of the source entity. The second exists because the feeds that
#: make up "what is going on" -- headlines, advisories -- arrive with no
#: edges at all, and asking a model to rediscover that "China" names China is
#: a cost with no return.
INFERENCE_MODE_AGENT = "agent"
INFERENCE_MODE_TEXT_MENTION = "text_mention"
#: ``spatial_proximity`` is the deterministic mode for what has a place but
#: no words: an edge from every source entity to every target entity within
#: ``radius_km`` of it, read through each type's declared geo binding. A
#: storm carries no headline naming the strait it sits beside.
INFERENCE_MODE_SPATIAL_PROXIMITY = "spatial_proximity"
INFERENCE_MODES: tuple[str, ...] = (
    INFERENCE_MODE_AGENT,
    INFERENCE_MODE_TEXT_MENTION,
    INFERENCE_MODE_SPATIAL_PROXIMITY,
)
#: A radius is a policy decision, so it has no default; it is bounded so a
#: policy cannot link everything to everything.
_RADIUS_KM_RANGE = (0.1, 5000.0)

#: A name shorter than this is never searched for by ``text_mention``: "Oil"
#: in a headline is not a mention of the commodity. Bounded both ways so a
#: policy cannot be talked into matching single letters or nothing.
DEFAULT_MINIMUM_NAME_LENGTH = 4
_MINIMUM_NAME_LENGTH_RANGE = (2, 64)

_DEFAULT_INFERENCE_POLICY: dict[str, Any] = {
    "schema": _POLICY_SCHEMA,
    "mode": INFERENCE_MODE_AGENT,
    "text_property": None,
    "minimum_name_length": DEFAULT_MINIMUM_NAME_LENGTH,
    "radius_km": None,
    "endpoint_limit": None,
    "candidate_limit": None,
    "confidence_threshold": 0.65,
    "auto_accept": False,
    "auto_accept_threshold": None,
    "evidence_properties": [],
    "from_entity_filters": {},
    "to_entity_filters": {},
    "model": None,
    "instructions": "",
}


class InvalidInferencePolicyError(ValueError):
    """Raised when relationship inference policy JSON is malformed."""


def normalize_relationship_inference_policy(
    policy: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Return a validated relationship-inference policy payload.

    The boolean ``RelationshipTypeDefinition.inference_enabled`` controls
    whether the projector may run. This JSON config only scopes candidate
    generation and model/review behavior for enabled relationship types.
    """

    if policy is not None and not isinstance(policy, dict):
        raise InvalidInferencePolicyError("inference_policy must be an object")
    raw = dict(policy or {})
    normalized = dict(_DEFAULT_INFERENCE_POLICY)
    mode = raw.get("mode", INFERENCE_MODE_AGENT)
    if mode not in INFERENCE_MODES:
        raise InvalidInferencePolicyError(
            f"mode must be one of {list(INFERENCE_MODES)!r}, got {mode!r}"
        )
    normalized["mode"] = mode
    text_property = _clean_optional_text(
        raw.get("text_property"), field_name="text_property", maximum=256
    )
    if mode == INFERENCE_MODE_TEXT_MENTION and not text_property:
        raise InvalidInferencePolicyError("text_mention inference requires text_property")
    if text_property and not _PROPERTY_RE.match(text_property):
        raise InvalidInferencePolicyError("text_property is not a valid property name")
    normalized["text_property"] = text_property
    minimum_name_length = raw.get("minimum_name_length", DEFAULT_MINIMUM_NAME_LENGTH)
    low, high = _MINIMUM_NAME_LENGTH_RANGE
    if (
        isinstance(minimum_name_length, bool)
        or not isinstance(minimum_name_length, int)
        or not low <= minimum_name_length <= high
    ):
        raise InvalidInferencePolicyError(
            f"minimum_name_length must be a whole number between {low} and {high}"
        )
    normalized["minimum_name_length"] = minimum_name_length
    radius_km: float | None = raw.get("radius_km")
    if mode == INFERENCE_MODE_SPATIAL_PROXIMITY and radius_km is None:
        raise InvalidInferencePolicyError("spatial_proximity inference requires radius_km")
    if radius_km is not None:
        if isinstance(radius_km, bool):
            raise InvalidInferencePolicyError("radius_km must be a number")
        try:
            radius_km = float(radius_km)
        except (TypeError, ValueError) as exc:
            raise InvalidInferencePolicyError("radius_km must be a number") from exc
        radius_low, radius_high = _RADIUS_KM_RANGE
        if not radius_low <= radius_km <= radius_high:
            raise InvalidInferencePolicyError(
                f"radius_km must be between {radius_low:g} and {radius_high:g} kilometres"
            )
    normalized["radius_km"] = radius_km
    normalized["endpoint_limit"] = _optional_positive_int(
        raw.get("endpoint_limit", normalized["endpoint_limit"]),
        "endpoint_limit",
    )
    normalized["candidate_limit"] = _optional_positive_int(
        raw.get("candidate_limit", normalized["candidate_limit"]),
        "candidate_limit",
    )
    normalized["confidence_threshold"] = _bounded_float(
        raw.get("confidence_threshold", normalized["confidence_threshold"]),
        "confidence_threshold",
    )
    raw_auto_accept = raw.get("auto_accept", False)
    if not isinstance(raw_auto_accept, bool):
        raise InvalidInferencePolicyError("auto_accept must be a boolean")
    normalized["auto_accept"] = raw_auto_accept
    auto_accept_threshold = raw.get("auto_accept_threshold")
    normalized["auto_accept_threshold"] = (
        None
        if auto_accept_threshold in (None, "")
        else _bounded_float(auto_accept_threshold, "auto_accept_threshold")
    )
    normalized["evidence_properties"] = _normalize_property_list(
        raw.get("evidence_properties", []),
        field_name="evidence_properties",
        maximum=_MAX_EVIDENCE_PROPERTIES,
    )
    normalized["from_entity_filters"] = _normalize_property_filters(
        raw.get("from_entity_filters", {}),
        field_name="from_entity_filters",
    )
    normalized["to_entity_filters"] = _normalize_property_filters(
        raw.get("to_entity_filters", {}),
        field_name="to_entity_filters",
    )
    normalized["model"] = _clean_optional_text(
        raw.get("model"),
        field_name="model",
        maximum=_MAX_MODEL_LENGTH,
    )
    normalized["instructions"] = (
        _clean_optional_text(
            raw.get("instructions"),
            field_name="instructions",
            maximum=_MAX_INSTRUCTIONS_LENGTH,
        )
        or ""
    )
    return normalized


def _optional_positive_int(value: Any, field_name: str) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise InvalidInferencePolicyError(f"{field_name} must be an integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidInferencePolicyError(f"{field_name} must be an integer") from exc
    if parsed < 1:
        raise InvalidInferencePolicyError(f"{field_name} must be at least 1")
    return parsed


def _bounded_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool):
        raise InvalidInferencePolicyError(f"{field_name} must be a number")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidInferencePolicyError(f"{field_name} must be a number") from exc
    if not 0.0 <= parsed <= 1.0:
        raise InvalidInferencePolicyError(f"{field_name} must be between 0 and 1")
    return parsed


def _clean_optional_text(value: Any, *, field_name: str, maximum: int) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    if len(text) > maximum:
        raise InvalidInferencePolicyError(f"{field_name} must be at most {maximum} characters")
    return text or None


def _normalize_property_list(value: Any, *, field_name: str, maximum: int) -> list[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise InvalidInferencePolicyError(f"{field_name} must be a list")
    if len(value) > maximum:
        raise InvalidInferencePolicyError(f"{field_name} must include at most {maximum} items")
    normalized: list[str] = []
    for item in value:
        name = _normalize_property_name(item, field_name)
        if name not in normalized:
            normalized.append(name)
    return normalized


def _normalize_property_filters(value: Any, *, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise InvalidInferencePolicyError(f"{field_name} must be an object")
    if len(value) > _MAX_FILTERS:
        raise InvalidInferencePolicyError(f"{field_name} must include at most {_MAX_FILTERS} keys")
    normalized: dict[str, Any] = {}
    for key, raw_value in value.items():
        name = _normalize_property_name(key, field_name)
        if isinstance(raw_value, dict):
            normalized[name] = _normalize_range_filter(raw_value, field_name=f"{field_name}.{name}")
            continue
        if isinstance(raw_value, list):
            raise InvalidInferencePolicyError(f"{field_name}.{name} must be a scalar value")
        normalized[name] = raw_value
    return normalized


#: A filter value may be a scalar (the property must equal it) or a range:
#: ``{"min": 4}``, ``{"max": 10}``, ``{"min": 4, "max": 10}``, optionally with
#: ``"allow_missing": true`` so an entity that carries no such property passes
#: rather than fails -- a magnitude floor that keeps the floods and the storms.
_RANGE_FILTER_KEYS = frozenset({"min", "max", "allow_missing"})


def _normalize_range_filter(value: dict[str, Any], *, field_name: str) -> dict[str, Any]:
    unknown = set(value) - _RANGE_FILTER_KEYS
    if unknown:
        raise InvalidInferencePolicyError(
            f"{field_name} range accepts only min, max and allow_missing"
        )
    normalized: dict[str, Any] = {}
    for bound in ("min", "max"):
        if bound not in value or value[bound] is None:
            continue
        raw = value[bound]
        if isinstance(raw, bool):
            raise InvalidInferencePolicyError(f"{field_name}.{bound} must be a number")
        try:
            normalized[bound] = float(raw)
        except (TypeError, ValueError) as exc:
            raise InvalidInferencePolicyError(f"{field_name}.{bound} must be a number") from exc
    if not normalized:
        raise InvalidInferencePolicyError(f"{field_name} range needs min or max")
    if "min" in normalized and "max" in normalized and normalized["min"] > normalized["max"]:
        raise InvalidInferencePolicyError(f"{field_name} range has min above max")
    allow_missing = value.get("allow_missing", False)
    if not isinstance(allow_missing, bool):
        raise InvalidInferencePolicyError(f"{field_name}.allow_missing must be true or false")
    normalized["allow_missing"] = allow_missing
    return normalized


def _normalize_property_name(value: Any, field_name: str) -> str:
    name = str(value or "").strip()
    if not name or not _PROPERTY_RE.fullmatch(name):
        raise InvalidInferencePolicyError(f"{field_name} contains an invalid property name")
    return name
