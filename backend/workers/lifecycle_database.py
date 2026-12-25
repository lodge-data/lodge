"""Dedicated owner lifecycle pools available only in an explicit system worker scope."""

from __future__ import annotations

import os
import threading
from typing import Literal

from sqlalchemy.engine import Engine

from backend.core.runtime.sessions import lifecycle_pool_limits
from backend.workers.access_context import require_system_access
from backend.workers.system_database import create_system_engine

_engines: dict[tuple[int, str], Engine] = {}
_lock = threading.Lock()


def lifecycle_engine(kind: Literal["heartbeat", "progress"]) -> Engine:
    from backend.config import settings

    require_system_access()
    key = (os.getpid(), kind)
    with _lock:
        if key not in _engines:
            size, overflow = lifecycle_pool_limits(
                getattr(settings, f"worker_{kind}_pool_size"),
                getattr(settings, f"worker_{kind}_max_overflow"),
                system=True,
            )
            _engines[key] = create_system_engine(
                pool_size=size,
                max_overflow=overflow,
                pool_timeout=5,
            )
        return _engines[key]
