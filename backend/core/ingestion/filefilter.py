"""
File-type pre-filtering for connectors and upload endpoints.

Rejects files that should never enter the extraction pipeline based on
filename, extension, or MIME type. Each connector may add its own filters
on top of these (e.g. Drive connector skips folders and Google Sheets).
"""

from pathlib import Path

OFFICE_TEMPLATE_EXTENSIONS = {".dot", ".dotm", ".dotx"}
BLOCKED_EXTENSIONS = {".msg", ".eml", ".mx24"}


def should_allow_file(filename: str) -> tuple[bool, str]:
    """Check whether a file should enter the text pipeline at all.

    Returns (allowed, reason). Called before downloading or extracting
    to reject known-bad file types cheaply.
    """
    name_lower = filename.lower()
    suffix = Path(name_lower).suffix

    if name_lower.startswith("~$"):
        return False, "office_temp"
    if suffix in OFFICE_TEMPLATE_EXTENSIONS:
        return False, "office_template"
    if suffix in BLOCKED_EXTENSIONS:
        return False, "blocked_extension"
    return True, "allowed"
