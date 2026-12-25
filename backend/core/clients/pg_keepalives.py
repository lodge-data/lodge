"""Shared TCP keepalive settings for synchronous Postgres engines.

Azure's load balancer silently drops TCP connections that sit idle for a
few minutes. ``pool_pre_ping`` only validates a connection at checkout; a
session held open across slow work (blob scans, provider fetches, long
tool calls) and then used again dies mid-session with
``psycopg2.OperationalError: SSL connection has been closed unexpectedly``
— which kills connector syncs and long agent tool calls. OS-level
keepalives make the kernel probe the link during those quiet stretches so the
connection stays pinned open.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

# libpq/psycopg2 connection arguments: probe after 120s of silence, every
# 30s, and give up (surfacing a prompt reconnectable error) after 3 misses.
# Read-only: SQLAlchemy holds the reference for the life of each engine, so
# a mutation here would leak into every pool. Copy before extending.
PG_KEEPALIVE_CONNECT_ARGS: Mapping[str, int] = MappingProxyType(
    {
        "keepalives": 1,
        "keepalives_idle": 120,
        "keepalives_interval": 30,
        "keepalives_count": 3,
    }
)

__all__ = ["PG_KEEPALIVE_CONNECT_ARGS"]
