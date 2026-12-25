"""Canonical JSON text used by PostgreSQL-native provenance writers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any


def postgres_json_text(value: Any) -> str:
    """Serialize JSON-safe values like PostgreSQL's canonical ``jsonb::text``."""

    def order(item: Any) -> Any:
        if isinstance(item, Mapping):
            return {
                str(key): order(child)
                for key, child in sorted(
                    item.items(),
                    key=lambda pair: (
                        len(str(pair[0]).encode("utf-8")),
                        str(pair[0]).encode("utf-8"),
                    ),
                )
            }
        if isinstance(item, list):
            return [order(child) for child in item]
        return item

    return json.dumps(order(value), ensure_ascii=False, separators=(", ", ": "))


__all__ = ["postgres_json_text"]
