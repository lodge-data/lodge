"""Protocol primitives for the OAI-PMH 2.0 adapter."""

from __future__ import annotations

import base64
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

# OAI-PMH 2.0 protocol constants.
OAI_PMH_VERSION = "2.0"
OAI_NAMESPACE = "http://www.openarchives.org/OAI/2.0/"
OAI_DC_NAMESPACE = "http://www.openarchives.org/OAI/2.0/oai_dc/"
DC_NAMESPACE = "http://purl.org/dc/elements/1.1/"
OAI_SCHEMA = "http://www.openarchives.org/OAI/2.0/OAI-PMH.xsd"
OAI_DC_SCHEMA = "http://www.openarchives.org/OAI/2.0/oai_dc.xsd"
DC_METADATA_PREFIX = "oai_dc"
PROTOCOL_GRANULARITY = "YYYY-MM-DDThh:mm:ssZ"

# Per-page record cap. The spec leaves this implementation-
# defined; 100 keeps responses readable while staying within
# the 8 MB body budget for Dublin Core records.
PAGE_SIZE = 100

# Cap rendered abstract length so a multi-kilobyte citation
# field (CitationMetadata.abstract is bounded at 16384 chars at
# write time) doesn't bloat every harvester
# response. 8 KB is generous for a Dublin Core abstract -- most
# DataCite records cap at ~2 KB. Truncated values get a
# trailing ellipsis so consumers can detect the cut.
ABSTRACT_RENDER_CAP = 8000


@dataclass(frozen=True)
class OaiError:
    """OAI-PMH error code and human-readable message."""

    code: str
    message: str


ERROR_BAD_VERB = "badVerb"
ERROR_BAD_ARGUMENT = "badArgument"
ERROR_BAD_RESUMPTION_TOKEN = "badResumptionToken"
ERROR_CANNOT_DISSEMINATE_FORMAT = "cannotDisseminateFormat"
ERROR_ID_DOES_NOT_EXIST = "idDoesNotExist"
ERROR_NO_RECORDS_MATCH = "noRecordsMatch"
ERROR_NO_SET_HIERARCHY = "noSetHierarchy"


_IDENTIFIER_RE = re.compile(r"^oai:(?P<repo>[^:]+):(?P<local>[0-9a-fA-F-]{36})$")


def make_identifier(repo_id: str, publication_id: uuid.UUID) -> str:
    """Compose the OAI identifier for one publication."""
    return f"oai:{repo_id}:{publication_id}"


def parse_identifier(identifier: str) -> Optional[uuid.UUID]:
    """Extract the publication UUID from an OAI identifier."""
    m = _IDENTIFIER_RE.match(identifier or "")
    if m is None:
        return None
    try:
        return uuid.UUID(m.group("local"))
    except ValueError:
        return None


_GRANULARITY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z)?$")


def parse_oai_datetime(value: str) -> Optional[datetime]:
    """Parse an OAI-PMH datestamp."""
    if not _GRANULARITY_RE.match(value):
        return None
    try:
        if "T" in value:
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def format_oai_datetime(dt: datetime) -> str:
    """Format a datetime per the protocol's seconds-granularity grammar."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def encode_resumption_token(*, offset: int, from_: Optional[str], until: Optional[str]) -> str:
    payload = {"o": offset, "f": from_, "u": until}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_resumption_token(
    token: str,
) -> Optional[tuple[int, Optional[str], Optional[str]]]:
    """Returns ``(offset, from_, until)`` on success."""
    try:
        padding = "=" * ((4 - len(token) % 4) % 4)
        raw = base64.urlsafe_b64decode(token + padding)
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    offset = payload.get("o")
    if not isinstance(offset, int) or offset < 0:
        return None
    f = payload.get("f")
    u = payload.get("u")
    if f is not None and not isinstance(f, str):
        return None
    if u is not None and not isinstance(u, str):
        return None
    return offset, f, u

