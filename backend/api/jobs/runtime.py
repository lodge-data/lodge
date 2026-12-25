"""Shared job API constants and Redis helpers."""

from __future__ import annotations

import redis

from backend.config import settings

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel.sheet.macroenabled.12",
    "text/csv",
    "text/tab-separated-values",
    "text/plain",
    "text/html",
}

ALLOWED_UPLOAD_CATEGORIES = {"documents", "spreadsheets"}

STAGING_TTL_SECONDS = 3600

STREAM_POLL_INTERVAL_SECONDS = 0.75
STREAM_HEARTBEAT_INTERVAL_SECONDS = 15.0
STREAM_MAX_DURATION_SECONDS = 14_400
TERMINAL_STATUSES = frozenset({"complete", "failed", "cancelled"})

_redis_client = None


def get_jobs_redis():
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.from_url(settings.redis_url)
    return _redis_client
