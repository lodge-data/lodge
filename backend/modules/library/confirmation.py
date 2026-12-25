"""Bind a user's confirmation to the exact access transition they reviewed."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def confirmation_token(operation: str, facts: Any) -> str:
    payload = json.dumps(
        {"operation": operation, "facts": facts}, sort_keys=True, default=str, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest()
