"""MQTT topic filter matching and the subscriptions a mapping implies."""

from __future__ import annotations

from backend.modules.machine_intake.config import IntakeMapping
from backend.modules.machine_intake.decode import SPARKPLUG_NAMESPACE


def filter_matches(topic_filter: str, topic: str) -> bool:
    """MQTT 3.1.1 wildcard semantics: ``+`` is one level, ``#`` the remainder."""

    filter_levels = topic_filter.split("/")
    topic_levels = topic.split("/")
    for index, level in enumerate(filter_levels):
        if level == "#":
            return index == len(filter_levels) - 1
        if index >= len(topic_levels):
            return False
        if level != "+" and level != topic_levels[index]:
            return False
    return len(filter_levels) == len(topic_levels)


def valid_filter(topic_filter: str) -> bool:
    levels = topic_filter.split("/")
    if not topic_filter or len(topic_filter) > 512 or "\0" in topic_filter:
        return False
    for index, level in enumerate(levels):
        if "#" in level and (level != "#" or index != len(levels) - 1):
            return False
        if "+" in level and level != "+":
            return False
    return True


def subscription_filters(mapping: IntakeMapping, extra: list[str] | None = None) -> list[str]:
    """Every topic filter the broker connection must subscribe to, deduplicated."""

    filters: list[str] = []
    for stream in mapping.streams:
        for selector in stream.selectors:
            if selector.kind == "sparkplug":
                groups = mapping.allowed_groups or ["#"]
                for group in groups:
                    wanted = (
                        f"{SPARKPLUG_NAMESPACE}/#"
                        if group == "#"
                        else (f"{SPARKPLUG_NAMESPACE}/{group}/#")
                    )
                    if wanted not in filters:
                        filters.append(wanted)
            elif selector.topic and selector.topic not in filters:
                filters.append(selector.topic)
    for topic_filter in extra or []:
        if topic_filter not in filters:
            filters.append(topic_filter)
    return filters


__all__ = ["filter_matches", "subscription_filters", "valid_filter"]
