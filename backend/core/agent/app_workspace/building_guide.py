"""The app building rules as one read, and the key that proves they were read.

The rules used to sit behind an optional capability lookup, and the agent wrote whole
apps without making it. A source write now needs the key printed with the guide. The key
is a digest of the text, so it needs no stored state and an edited rule asks for a new read.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from typing import Any

from backend.core.agent.app_workspace.building_rules import (
    APP_FRAME_RULE,
    COMPANION_OBJECT_RULE,
    DATA_RULES,
    DURABLE_STATE_RULE,
    FINISH_CHECKLIST,
    LAYOUT_RULES,
    NATIVE_VIEWS_RULE,
    NONFUNCTIONAL_CONTENT_RULE,
)

READ_BUILDING_GUIDE = "read_building_guide"

_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("How the app looks and reads", (*LAYOUT_RULES, NONFUNCTIONAL_CONTENT_RULE)),
    ("How it reads data", DATA_RULES),
    ("How it saves", (DURABLE_STATE_RULE, COMPANION_OBJECT_RULE)),
    ("Browser limits", (APP_FRAME_RULE,)),
    ("Maps, graphs and video", (NATIVE_VIEWS_RULE,)),
    ("Before calling it done", (FINISH_CHECKLIST,)),
)


@lru_cache(maxsize=1)
def building_guide() -> dict[str, Any]:
    """The guide text with its key."""
    text = "\n\n".join(
        f"# {title}\n" + "\n".join(f"- {rule}" for rule in rules) for title, rules in _SECTIONS
    )
    return {"guide_key": hashlib.sha256(text.encode()).hexdigest()[:8], "guide": text}


def require_building_guide(guide_key: object) -> None:
    """Refuse a source write from an agent that has not read the current guide."""
    if guide_key != building_guide()["guide_key"]:
        raise ValueError(
            "Read the app building guide before writing app source: call query_app_workspace "
            f"with action={READ_BUILDING_GUIDE}, follow it, and pass the guide_key it returns."
        )


__all__ = ["READ_BUILDING_GUIDE", "building_guide", "require_building_guide"]
