"""Asset presence service.

Tracks which users are actively viewing a given asset using Redis TTL keys.
No WebSocket required — callers heartbeat every 15 s; a 45 s TTL means a
single missed heartbeat does not evict the viewer (3× safety margin).

Key shape:
    lodge:presence:{kind}:{asset_id}

Each key is a Redis hash mapping:
    {str(user_id): json_blob}

where ``json_blob`` encodes ``{"display_name": str, "avatar_url": str | None,
"joined_at": iso_utc_str}``.

Callers are responsible for:
- Calling ``heartbeat`` on mount and every 15 s while the view is open.
- Calling ``leave`` on unmount (best-effort; TTL handles the no-clean-up case).
- Checking project authorization before calling any function here.
"""

from backend.modules.presence.service import (
    PresenceEntry,
    heartbeat,
    leave,
    list_viewers,
)

__all__ = ["PresenceEntry", "heartbeat", "leave", "list_viewers"]
