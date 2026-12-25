"""Contract-defined property conflicts that make two entities distinct."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from difflib import SequenceMatcher
from typing import Any

from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
)

_NON_ALNUM = re.compile(r"[^A-Z0-9]+")
_US_STATE_TOKENS = frozenset(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT "
    "NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY "
    "ALABAMA ALASKA ARIZONA ARKANSAS CALIFORNIA COLORADO CONNECTICUT DELAWARE "
    "FLORIDA GEORGIA HAWAII IDAHO ILLINOIS INDIANA IOWA KANSAS KENTUCKY LOUISIANA "
    "MAINE MARYLAND MASSACHUSETTS MICHIGAN MINNESOTA MISSISSIPPI MISSOURI MONTANA "
    "NEBRASKA NEVADA NEWHAMPSHIRE NEWJERSEY NEWMEXICO NEWYORK NORTHCAROLINA "
    "NORTHDAKOTA OHIO OKLAHOMA OREGON PENNSYLVANIA RHODEISLAND SOUTHCAROLINA "
    "SOUTHDAKOTA TENNESSEE TEXAS UTAH VERMONT VIRGINIA WASHINGTON WESTVIRGINIA "
    "WISCONSIN WYOMING".split()
)
_SUPPORTED_NORMALIZATIONS = frozenset({"address", "identifier", "location_name", "text"})
_ADDRESS_TOKENS = {
    "AVENUE": "AVE",
    "BOULEVARD": "BLVD",
    "CIRCLE": "CIR",
    "CO": "COUNTY",
    "COURT": "CT",
    "CTH": "COUNTYRD",
    "DRIVE": "DR",
    "EAST": "E",
    "EXPRESSWAY": "EXPY",
    "HIGHWAY": "HWY",
    "LANE": "LN",
    "NORTH": "N",
    "NORTHEAST": "NE",
    "NORTHWEST": "NW",
    "PARKWAY": "PKWY",
    "PLACE": "PL",
    "ROAD": "RD",
    "ROUTE": "RT",
    "SAINT": "ST",
    "SOUTH": "S",
    "SOUTHEAST": "SE",
    "SOUTHWEST": "SW",
    "STREET": "ST",
    "TERRACE": "TER",
    "TRAIL": "TRL",
    "WEST": "W",
}
_ADDRESS_DIRECTIONS = frozenset({"N", "S", "E", "W", "NE", "NW", "SE", "SW"})
_ADDRESS_SIMILARITY_THRESHOLD = 0.9
_ADDRESS_CORE_SIMILARITY_THRESHOLD = 0.84
_ADDRESS_ROUTE_TOKENS = frozenset(
    {
        "AVE",
        "BLVD",
        "CIR",
        "COUNTY",
        "COUNTYRD",
        "CT",
        "DR",
        "EXPY",
        "HWY",
        "LN",
        "PKWY",
        "PL",
        "RD",
        "RT",
        "ST",
        "TER",
        "TRL",
    }
)
_ADDRESS_UNIT_TOKENS = frozenset(
    {"APT", "APARTMENT", "BLDG", "BUILDING", "ROOM", "STE", "SUITE", "UNIT"}
)
_ADDRESS_NUMBER_TOKENS = {
    "ONE": "1",
    "FIRST": "1ST",
    "TWO": "2",
    "SECOND": "2ND",
    "THREE": "3",
    "THIRD": "3RD",
    "FOUR": "4",
    "FOURTH": "4TH",
    "FIVE": "5",
    "FIFTH": "5TH",
    "SIX": "6",
    "SIXTH": "6TH",
    "SEVEN": "7",
    "SEVENTH": "7TH",
    "EIGHT": "8",
    "EIGHTH": "8TH",
    "NINE": "9",
    "NINTH": "9TH",
    "TEN": "10",
    "TENTH": "10TH",
    "ELEVEN": "11",
    "ELEVENTH": "11TH",
    "TWELVE": "12",
    "TWELFTH": "12TH",
}
_ADDRESS_PREMISE = re.compile(r"^\d+[A-Z]?(?:-\d+)?$")
_ADDRESS_ALPHANUMERIC_PREMISE = re.compile(r"^[A-Z]\d+[A-Z]?(?:-\d+)?$")
_ADDRESS_GRID_SEGMENT = re.compile(r"[NSEW]\d+")
_ADDRESS_GRID_PREMISE = re.compile(r"^(?:[NSEW]\d+){1,2}$")
_ADDRESS_ORDINAL = re.compile(r"^(\d+)(?:ST|ND|RD|TH)$")


def validate_property_conflict_rules(rules: list[dict[str, Any]]) -> None:
    """Reject malformed configured property rules instead of silently ignoring them."""

    for index, rule in enumerate(rules):
        if str(rule.get("kind") or "").strip() != "conflicting_property":
            continue
        if not _property_path(rule.get("path")):
            raise InvalidResolutionContractError(
                f"cannot_link_rules[{index}] conflicting_property requires a non-empty path"
            )
        normalization = str(rule.get("normalization") or "text").strip()
        if normalization not in _SUPPORTED_NORMALIZATIONS:
            raise InvalidResolutionContractError(
                f"cannot_link_rules[{index}] has unsupported normalization: {normalization!r}"
            )
        if "required" in rule and not isinstance(rule["required"], bool):
            raise InvalidResolutionContractError(
                f"cannot_link_rules[{index}] required must be a boolean"
            )
        aliases = rule.get("value_aliases")
        if aliases is not None:
            if (
                not isinstance(aliases, dict)
                or not aliases
                or any(
                    not isinstance(key, str)
                    or not key.strip()
                    or not isinstance(value, str)
                    or not value.strip()
                    for key, value in aliases.items()
                )
            ):
                raise InvalidResolutionContractError(
                    f"cannot_link_rules[{index}] value_aliases requires non-empty string pairs"
                )
            normalized: dict[str, str] = {}
            for key, value in aliases.items():
                key = _normalize(key, normalization=normalization)
                value = _normalize(value, normalization=normalization)
                if not key or not value or (key in normalized and normalized[key] != value):
                    raise InvalidResolutionContractError(
                        f"cannot_link_rules[{index}] value_aliases has conflicting aliases"
                    )
                normalized[key] = value
            if any(key in normalized and normalized[key] != key for key in normalized.values()):
                raise InvalidResolutionContractError(
                    f"cannot_link_rules[{index}] canonical alias values must not be remapped"
                )
        if "blocking" in rule and not isinstance(rule["blocking"], bool):
            raise InvalidResolutionContractError(
                f"cannot_link_rules[{index}] blocking must be a boolean"
            )


def conflicting_property_paths(
    left_properties: dict[str, Any] | None,
    right_properties: dict[str, Any] | None,
    *,
    rules: list[dict[str, Any]],
) -> list[str]:
    """Return configured paths whose two present values materially disagree."""

    conflicts: list[str] = []
    for rule in rules:
        if str(rule.get("kind") or "").strip() != "conflicting_property":
            continue
        path = _property_path(rule.get("path"))
        if not path:
            continue
        left = _value_at_path(left_properties or {}, path)
        right = _value_at_path(right_properties or {}, path)
        if left is None or right is None:
            continue
        normalization = str(rule.get("normalization") or "text").strip()
        left_normalized = _rule_value(left, rule)
        right_normalized = _rule_value(right, rule)
        if (
            left_normalized
            and right_normalized
            and not _equivalent(
                left_normalized,
                right_normalized,
                normalization=normalization,
            )
        ):
            conflicts.append(".".join(path))
    return conflicts


def unverified_property_paths(
    properties: Iterable[dict[str, Any]],
    *,
    rules: list[dict[str, Any]],
) -> list[str]:
    """Required facts must be present and consistent on every source member."""
    required_rules = [
        rule
        for rule in rules
        if str(rule.get("kind") or "").strip() == "conflicting_property" and rule.get("required")
    ]
    if not required_rules:
        return []
    members = list(properties)
    paths = []
    for rule in required_rules:
        path = _property_path(rule.get("path"))
        values = {_rule_value(_value_at_path(member, path), rule) for member in members}
        if not values or "" in values or len(values) != 1:
            paths.append(".".join(path))
    return paths


def property_comparison_values(
    properties: dict[str, Any], *, rules: list[dict[str, Any]]
) -> dict[str, str]:
    """Use the contract's fact vocabulary in statistical field comparisons."""

    return {
        ".".join(path): _rule_value(_value_at_path(properties, path), rule)
        for rule in rules
        if rule.get("kind") == "conflicting_property"
        if (path := _property_path(rule.get("path")))
    }


def _rule_value(value: Any, rule: dict[str, Any]) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    normalization = str(rule.get("normalization") or "text").strip()
    normalized = _normalize(value, normalization=normalization)
    aliases = rule.get("value_aliases")
    if aliases is None:
        return normalized
    known = {
        _normalize(key, normalization=normalization): _normalize(
            target, normalization=normalization
        )
        for key, target in aliases.items()
    }
    # Canonical alias values are accepted too; all other values remain unknown.
    return known.get(normalized, normalized if normalized in known.values() else "")


def _property_path(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, str):
        return tuple(part for part in raw.split(".") if part)
    if isinstance(raw, list):
        return tuple(str(part).strip() for part in raw if str(part).strip())
    return ()


def _value_at_path(properties: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = properties
    for part in path:
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _normalize(value: Any, *, normalization: str) -> str:
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode()
    if normalization == "address":
        text = re.sub(r"(?<=\d),(?=\d)", "", text)
    tokens = [token for token in _NON_ALNUM.sub(" ", text.upper()).split() if token]
    if normalization == "identifier":
        tokens = [token.lstrip("0") or "0" if token.isdigit() else token for token in tokens]
    if normalization == "address":
        tokens = [
            _ADDRESS_NUMBER_TOKENS.get(token, _ADDRESS_TOKENS.get(token, token)) for token in tokens
        ]
        tokens = _combine_direction_tokens(tokens)
        tokens = _trim_address_unit(tokens)
        tokens = [
            _ADDRESS_ORDINAL.sub(r"\1", token) if index > 0 else token
            for index, token in enumerate(tokens)
        ]
        if len(tokens) >= 2 and tokens[0] in _ADDRESS_DIRECTIONS and tokens[1].isdigit():
            tokens = [f"{tokens[0]}{tokens[1]}", *tokens[2:]]
    if normalization == "location_name":
        if tokens[:2] == ["CITY", "OF"]:
            tokens = tokens[2:]
        tokens = [
            "SAINT" if token == "ST" else "MOUNT" if token == "MT" else token for token in tokens
        ]
        while tokens and tokens[-1] in _US_STATE_TOKENS:
            tokens.pop()
    separator = " " if normalization == "address" else ""
    return separator.join(tokens)


def _equivalent(left: str, right: str, *, normalization: str) -> bool:
    if left == right:
        return True
    if normalization == "location_name":
        return SequenceMatcher(None, left, right).ratio() >= 0.84
    if normalization == "address":
        return _addresses_equivalent(left, right)
    return False


def _addresses_equivalent(left: str, right: str) -> bool:
    """Accept ordinary address variants without conflating opposite directions."""

    left_tokens = left.split()
    right_tokens = right.split()
    if not left_tokens or not right_tokens:
        return False
    left_premise = _address_premise(left_tokens)
    right_premise = _address_premise(right_tokens)
    if (
        left_premise
        and right_premise
        and not _address_premises_equivalent(left_premise, right_premise)
    ):
        return False

    left_directions = _address_directions(left_tokens)
    right_directions = _address_directions(right_tokens)
    if left_directions and right_directions and left_directions != right_directions:
        return False

    if (
        SequenceMatcher(None, "".join(left_tokens), "".join(right_tokens)).ratio()
        >= _ADDRESS_SIMILARITY_THRESHOLD
    ):
        return True
    if left_premise and right_premise and _address_premises_equivalent(left_premise, right_premise):
        left_core = _address_core(left_tokens)
        right_core = _address_core(right_tokens)
        if _is_grid_premise(left_premise) and not (left_core and right_core):
            return True
        return bool(left_core and right_core) and (
            SequenceMatcher(None, left_core, right_core).ratio()
            >= _ADDRESS_CORE_SIMILARITY_THRESHOLD
        )
    if not left_premise or not right_premise:
        left_core = _address_core(left_tokens)
        right_core = _address_core(right_tokens)
        return bool(left_core and right_core) and left_core == right_core
    return False


def _trim_address_unit(tokens: list[str]) -> list[str]:
    for index in range(len(tokens)):
        marker_length = _address_unit_marker_length(tokens, index)
        if marker_length == 0:
            continue
        if index > 0:
            return tokens[:index]
        remainder_index = marker_length
        if remainder_index < len(tokens) and tokens[remainder_index].isdigit():
            remainder_index += 1
        return tokens[remainder_index:]
    return tokens


def _combine_direction_tokens(tokens: list[str]) -> list[str]:
    combined: list[str] = []
    index = 0
    while index < len(tokens):
        if index + 1 < len(tokens):
            direction = tokens[index] + tokens[index + 1]
            if direction in {"NE", "NW", "SE", "SW"}:
                combined.append(direction)
                index += 2
                continue
        combined.append(tokens[index])
        index += 1
    return combined


def _address_unit_marker_length(tokens: list[str], index: int) -> int:
    if tokens[index] in _ADDRESS_UNIT_TOKENS or tokens[index] == "POBOX":
        return 1
    if tokens[index : index + 2] == ["PO", "BOX"]:
        return 2
    if tokens[index : index + 3] == ["P", "O", "BOX"]:
        return 3
    return 0


def _address_premise(tokens: list[str]) -> tuple[str, ...]:
    premise, _ = _address_premise_parts(tokens)
    return premise


def _address_premise_parts(tokens: list[str]) -> tuple[tuple[str, ...], int]:
    if not tokens:
        return (), 0
    first = tokens[0]
    if _ADDRESS_PREMISE.fullmatch(first):
        return (first,), 1
    if _ADDRESS_GRID_PREMISE.fullmatch(first):
        segments = tuple(_ADDRESS_GRID_SEGMENT.findall(first))
        if len(segments) == 1 and len(tokens) > 1:
            second = tokens[1]
            if _ADDRESS_GRID_PREMISE.fullmatch(second):
                second_segments = tuple(_ADDRESS_GRID_SEGMENT.findall(second))
                if len(second_segments) == 1:
                    return segments + second_segments, 2
        if segments:
            return segments, 1
    if _ADDRESS_ALPHANUMERIC_PREMISE.fullmatch(first):
        return (first,), 1
    return (), 0


def _address_directions(tokens: list[str]) -> frozenset[str]:
    _, premise_length = _address_premise_parts(tokens)
    street = tokens[premise_length:]
    directions: set[str] = set()
    if street and street[0] in _ADDRESS_DIRECTIONS:
        if any(token not in _ADDRESS_ROUTE_TOKENS for token in street[1:]):
            directions.add(street[0])
    if street and street[-1] in _ADDRESS_DIRECTIONS:
        if any(token not in _ADDRESS_ROUTE_TOKENS for token in street[:-1]):
            directions.add(street[-1])
    return frozenset(directions)


def _is_grid_premise(premise: tuple[str, ...]) -> bool:
    return bool(premise) and all(_ADDRESS_GRID_PREMISE.fullmatch(segment) for segment in premise)


def _address_premises_equivalent(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    if left == right:
        return True
    if len(left) != 1 or len(right) != 1:
        return False
    left_value, right_value = left[0], right[0]
    if left_value[:1] in _ADDRESS_DIRECTIONS and left_value[1:] == right_value:
        return True
    return right_value[:1] in _ADDRESS_DIRECTIONS and right_value[1:] == left_value


def _address_core(tokens: list[str]) -> str:
    _, premise_length = _address_premise_parts(tokens)
    directions = _address_directions(tokens)
    core = [
        _ADDRESS_ORDINAL.sub(r"\1", token)
        for token in tokens[premise_length:]
        if token not in directions and token not in _ADDRESS_ROUTE_TOKENS
    ]
    return "".join(core)


__all__ = ["conflicting_property_paths", "validate_property_conflict_rules"]
