"""Server-Sent Events formatting helper.

Single home for the SSE wire format so adders of new stream endpoints
don't each invent their own ``f"event: ...\\ndata: ...\\n\\n"`` chant.
The format itself is fixed by the spec
(https://html.spec.whatwg.org/multipage/server-sent-events.html); this
helper exists purely to centralise the JSON-serialisation policy.
"""

import json
from typing import Any

from backend.core.public_errors import scrub_json_body


def format_sse(event_type: str, data: Any) -> str:
    """Format one SSE event frame.

    ``data`` is JSON-serialised with ``default=str`` so callers can pass
    UUIDs / datetimes without per-call conversion. Empty dicts / objects
    serialise to ``{}`` (still valid SSE data). Raw internal error text in an
    error field is replaced, as it is in every JSON answer
    (``backend/core/public_errors.py``).

    Returns the full frame including the terminating blank line that
    marks the end of the event per the spec.
    """
    payload = json.dumps(data, default=str)
    scrubbed = scrub_json_body(payload.encode("utf-8"), source=f"event stream {event_type}")
    if scrubbed is not None:
        payload = scrubbed.decode("utf-8")
    return f"event: {event_type}\ndata: {payload}\n\n"
