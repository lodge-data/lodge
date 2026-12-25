"""The same large-file admission rules for connector preview and execution."""

import re

from backend.config import settings
from backend.core.security.malware import max_scannable_upload_bytes


def missing_media_size_reason(size: int, category: str, connector_type: str) -> str | None:
    if connector_type == "google_drive" and category in {"audio", "video"} and size <= 0:
        return "A positive Drive source size is required for media files"
    return None


def large_file_block_reason(size: int, checksum: str | None, connector_type: str) -> str | None:
    if size <= settings.max_upload_bytes:
        return None
    limit = max_scannable_upload_bytes(settings.max_chunked_upload_bytes)
    if size > limit:
        return f"File exceeds the {limit}-byte safety-check limit"
    if connector_type != "google_drive":
        return f"This connection supports files up to {settings.max_upload_bytes} bytes"
    if size > settings.connector_staging_limit_bytes:
        return (
            f"File exceeds the {settings.connector_staging_limit_bytes}-byte transfer staging limit"
        )
    if not checksum or re.fullmatch(r"[0-9a-fA-F]{32}", checksum) is None:
        return "A Drive source checksum is required for large files"
    return None
